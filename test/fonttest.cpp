// Test glue for the sfpro_latin Zygisk font preloader. Loaded by the system linker inside the
// app_process based harness (FontPreloadTest). It loads the real module library through
// zygisk_module_entry with a fake Zygisk API table and drives the module's four callbacks in the
// same order a Zygisk implementation would call them.

#include <jni.h>

#include <dlfcn.h>
#include <errno.h>
#include <link.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#include "zygisk.hpp"

using zygisk::AppSpecializeArgs;
using zygisk::ServerSpecializeArgs;
using zygisk::internal::api_table;
using zygisk::internal::module_abi;

namespace {

module_abi* g_module = nullptr;
int g_phase = 0;
// Index 1..4: preApp, postApp, preServer, postServer. -1 means the callback was not reached.
int g_options[5] = {-1, -1, -1, -1, -1};

bool fakeRegisterModule(api_table*, module_abi* abi) {
    g_module = abi;
    return true;
}

void fakeSetOption(void*, zygisk::Option option) {
    if (g_phase >= 1 && g_phase <= 4) {
        g_options[g_phase] = static_cast<int>(option);
    }
}

int fakeConnectCompanion(void*) {
    return -1;
}

int fakeGetModuleDir(void*) {
    return -1;
}

uint32_t fakeGetFlags(void*) {
    return 0;
}

// Byte-compatible mirrors of the two argument structs, which cannot be constructed because
// their default constructors are deleted and they hold reference members.
struct AppArgsStorage {
    jint* uid;
    jint* gid;
    jintArray* gids;
    jint* runtime_flags;
    jobjectArray* rlimits;
    jint* mount_external;
    jstring* se_info;
    jstring* nice_name;
    jstring* instruction_set;
    jstring* app_data_dir;
    jintArray* fds_to_ignore;
    jboolean* is_child_zygote;
    jboolean* is_top_app;
    jobjectArray* pkg_data_info_list;
    jobjectArray* whitelisted_data_info_list;
    jboolean* mount_data_dirs;
    jboolean* mount_storage_dirs;
    jboolean* mount_sysprop_overrides;
};

struct ServerArgsStorage {
    jint* uid;
    jint* gid;
    jintArray* gids;
    jint* runtime_flags;
    jlong* permitted_capabilities;
    jlong* effective_capabilities;
};

jstring fail(JNIEnv* env, const char* what) {
    const char* error = dlerror();
    char out[512];
    snprintf(out, sizeof(out), "FAIL %s: %s", what, error ? error : "no detail");
    return env->NewStringUTF(out);
}

// ---- Fault injection: make libhwui's fopen() fail for chosen paths -------------------------
//
// The system font loader in libhwui opens font files with fopen(). After an app's module mounts
// are restored, fopen() fails for the module's font files. This reproduces exactly that failure
// inside one process, without touching any mount: every pointer to fopen in libhwui's writable
// segments is replaced with HookedFopen, which answers "no such file" for the listed paths.

using FopenFn = FILE* (*)(const char*, const char*);

constexpr int kMaxHiddenPaths = 16;
char* g_hiddenPaths[kMaxHiddenPaths] = {};
int g_hiddenPathCount = 0;
FopenFn g_realFopen = nullptr;

// ---- Fault injection 2: answer libhwui's fopen() for one path with another file -----------------
//
// Before a new font is installed, its path still holds the old file. With this table the hook
// answers a path with a candidate file instead, so the loader sees what the installed module will
// put there. The table can be replaced at any time, which is how a process with its module mounts
// restored is modelled: after the warm-up the path answers with the system's own file again.

constexpr int kMaxReplacedPaths = 16;
char* g_replacedPaths[kMaxReplacedPaths] = {};
char* g_replacementFiles[kMaxReplacedPaths] = {};
int g_replacedPathCount = 0;

FILE* HookedFopen(const char* path, const char* mode) {
    for (int i = 0; i < g_hiddenPathCount; ++i) {
        if (strcmp(path, g_hiddenPaths[i]) == 0) {
            errno = ENOENT;
            return nullptr;
        }
    }
    for (int i = 0; i < g_replacedPathCount; ++i) {
        if (strcmp(path, g_replacedPaths[i]) == 0) {
            return g_realFopen(g_replacementFiles[i], mode);
        }
    }
    return g_realFopen(path, mode);
}

/** pairs: "path=file" entries; an empty array clears the table. */
void SetReplacedFontPaths(JNIEnv* env, jobjectArray pairs) {
    for (int i = 0; i < g_replacedPathCount; ++i) {
        free(g_replacedPaths[i]);
        free(g_replacementFiles[i]);
    }
    g_replacedPathCount = 0;
    jsize count = env->GetArrayLength(pairs);
    for (jsize i = 0; i < count; ++i) {
        auto pair = static_cast<jstring>(env->GetObjectArrayElement(pairs, i));
        const char* utf = env->GetStringUTFChars(pair, nullptr);
        if (utf != nullptr) {
            const char* separator = strchr(utf, '=');
            if (separator != nullptr && g_replacedPathCount < kMaxReplacedPaths) {
                g_replacedPaths[g_replacedPathCount] = strndup(utf, separator - utf);
                g_replacementFiles[g_replacedPathCount] = strdup(separator + 1);
                ++g_replacedPathCount;
            }
            env->ReleaseStringUTFChars(pair, utf);
        }
        env->DeleteLocalRef(pair);
    }
}

int ProtectionOf(uintptr_t address) {
    FILE* file = fopen("/proc/self/maps", "r");  // this file's own fopen, not the hook
    if (file == nullptr) {
        return -1;
    }
    char line[1024];
    int result = -1;
    while (fgets(line, sizeof(line), file) != nullptr) {
        unsigned long start = 0;
        unsigned long end = 0;
        char permissions[8] = {};
        if (sscanf(line, "%lx-%lx %7s", &start, &end, permissions) != 3) {
            continue;
        }
        if (address < start || address >= end) {
            continue;
        }
        result = 0;
        if (permissions[0] == 'r') result |= PROT_READ;
        if (permissions[1] == 'w') result |= PROT_WRITE;
        if (permissions[2] == 'x') result |= PROT_EXEC;
        break;
    }
    fclose(file);
    return result;
}

struct PatchContext {
    uintptr_t target;
    int patched;
};

int OnPhdr(struct dl_phdr_info* info, size_t, void* data) {
    PatchContext* context = static_cast<PatchContext*>(data);
    const char* name = info->dlpi_name;
    if (name == nullptr || strstr(name, "/libhwui.so") == nullptr) {
        return 0;
    }
    for (int i = 0; i < info->dlpi_phnum; ++i) {
        const ElfW(Phdr)& header = info->dlpi_phdr[i];
        if (header.p_type != PT_LOAD || (header.p_flags & PF_W) == 0) {
            continue;
        }
        uintptr_t start = info->dlpi_addr + header.p_vaddr;
        uintptr_t end = start + header.p_memsz;
        for (uintptr_t slot = (start + 7) & ~uintptr_t(7); slot + sizeof(uintptr_t) <= end;
             slot += sizeof(uintptr_t)) {
            if (*reinterpret_cast<uintptr_t*>(slot) != context->target) {
                continue;
            }
            uintptr_t page = slot & ~uintptr_t(0xfff);
            int original = ProtectionOf(slot);
            if (original < 0 ||
                mprotect(reinterpret_cast<void*>(page), 0x1000, PROT_READ | PROT_WRITE) != 0) {
                continue;
            }
            *reinterpret_cast<uintptr_t*>(slot) = reinterpret_cast<uintptr_t>(&HookedFopen);
            mprotect(reinterpret_cast<void*>(page), 0x1000, original);
            ++context->patched;
        }
    }
    return 1;
}

int PatchFopen(uintptr_t target) {
    PatchContext context{target, 0};
    dl_iterate_phdr(OnPhdr, &context);
    return context.patched;
}

}  // namespace

extern "C" JNIEXPORT jint JNICALL
Java_FontPreloadTest_installFopenHook(JNIEnv*, jclass) {
    g_realFopen = reinterpret_cast<FopenFn>(dlsym(RTLD_DEFAULT, "fopen"));
    if (g_realFopen == nullptr) {
        return -1;
    }
    return PatchFopen(reinterpret_cast<uintptr_t>(g_realFopen));
}

extern "C" JNIEXPORT void JNICALL
Java_FontPreloadTest_setHiddenFontPaths(JNIEnv* env, jclass, jobjectArray paths) {
    jsize count = env->GetArrayLength(paths);
    for (jsize i = 0; i < count; ++i) {
        jstring path = static_cast<jstring>(env->GetObjectArrayElement(paths, i));
        const char* utf = env->GetStringUTFChars(path, nullptr);
        if (utf != nullptr) {
            if (g_hiddenPathCount < kMaxHiddenPaths) {
                g_hiddenPaths[g_hiddenPathCount++] = strdup(utf);
            }
            env->ReleaseStringUTFChars(path, utf);
        }
        env->DeleteLocalRef(path);
    }
}

extern "C" JNIEXPORT void JNICALL
Java_EmojiRenderTest_setReplacedFontPaths(JNIEnv* env, jclass, jobjectArray pairs) {
    SetReplacedFontPaths(env, pairs);
}

extern "C" JNIEXPORT jstring JNICALL
Java_FontPreloadTest_runModuleNative(JNIEnv* env, jclass, jstring jModulePath) {
    const char* path = env->GetStringUTFChars(jModulePath, nullptr);
    void* handle = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (handle == nullptr) {
        const char* error = dlerror();
        char out[512];
        snprintf(out, sizeof(out), "FAIL dlopen %s: %s", path, error ? error : "no detail");
        env->ReleaseStringUTFChars(jModulePath, path);
        return env->NewStringUTF(out);
    }
    env->ReleaseStringUTFChars(jModulePath, path);

    using Entry = void (*)(api_table*, JNIEnv*);
    Entry entry = reinterpret_cast<Entry>(dlsym(handle, "zygisk_module_entry"));
    if (entry == nullptr) {
        jstring message = fail(env, "dlsym zygisk_module_entry");
        dlclose(handle);
        return message;
    }

    api_table table = {};
    table.impl = nullptr;
    table.registerModule = fakeRegisterModule;
    table.hookJniNativeMethods = nullptr;
    table.pltHookRegister = nullptr;
    table.exemptFd = nullptr;
    table.pltHookCommit = nullptr;
    table.connectCompanion = fakeConnectCompanion;
    table.setOption = fakeSetOption;
    table.getModuleDir = fakeGetModuleDir;
    table.getFlags = fakeGetFlags;

    entry(&table, env);
    if (g_module == nullptr) {
        dlclose(handle);
        return env->NewStringUTF("FAIL module did not register itself");
    }
    long apiVersion = g_module->api_version;

    jint uid = 10123;
    jint gid = 10123;
    jint runtime_flags = 0;
    jint mount_external = 0;
    jintArray gids = nullptr;
    jobjectArray rlimits = nullptr;
    jstring se_info = env->NewStringUTF("default:targetSdkVersion=36");
    jstring nice_name = env->NewStringUTF("com.google.android.apps.photos");
    jstring instruction_set = env->NewStringUTF("arm64");
    jstring app_data_dir = env->NewStringUTF("/data/user/0/com.google.android.apps.photos");
    AppArgsStorage app{&uid,
                       &gid,
                       &gids,
                       &runtime_flags,
                       &rlimits,
                       &mount_external,
                       &se_info,
                       &nice_name,
                       &instruction_set,
                       &app_data_dir,
                       nullptr,
                       nullptr,
                       nullptr,
                       nullptr,
                       nullptr,
                       nullptr,
                       nullptr,
                       nullptr};

    g_phase = 1;
    g_module->preAppSpecialize(g_module->impl, reinterpret_cast<AppSpecializeArgs*>(&app));
    g_phase = 2;
    g_module->postAppSpecialize(g_module->impl, reinterpret_cast<const AppSpecializeArgs*>(&app));

    jint server_uid = 1000;
    jint server_gid = 1000;
    jint server_flags = 0;
    jintArray server_gids = nullptr;
    jlong permitted = 0;
    jlong effective = 0;
    ServerArgsStorage server{&server_uid, &server_gid, &server_gids, &server_flags, &permitted,
                             &effective};

    g_phase = 3;
    g_module->preServerSpecialize(g_module->impl, reinterpret_cast<ServerSpecializeArgs*>(&server));
    g_phase = 4;
    g_module->postServerSpecialize(g_module->impl,
                                   reinterpret_cast<const ServerSpecializeArgs*>(&server));

    // The option value 1 is zygisk::Option::DLCLOSE_MODULE_LIBRARY.
    char out[256];
    snprintf(out, sizeof(out), "OK api=%ld preApp=%d postApp=%d preServer=%d postServer=%d", apiVersion,
             g_options[1], g_options[2], g_options[3], g_options[4]);

    // A real Zygisk unloads the module after postAppSpecialize. Do the same and stay alive.
    g_module = nullptr;
    dlclose(handle);

    env->DeleteLocalRef(se_info);
    env->DeleteLocalRef(nice_name);
    env->DeleteLocalRef(instruction_set);
    env->DeleteLocalRef(app_data_dir);
    return env->NewStringUTF(out);
}
