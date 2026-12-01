// sfpro_latin 的 Zygisk 字体预加载库 (产物 module/zygisk/arm64-v8a.so)
//
// 为什么需要它:
//   系统字体表在 system_server 里只生成一次, 再通过共享内存发给所有应用。表里的字体只记路径,
//   各应用在第一次排版文字时才按路径去读文件。Play Integrity Fix、Unlimited Photos 这类模块
//   会让 Zygisk 在各自指定的进程里还原模块挂载, 于是这些进程里由本模块新增的字体文件不存在,
//   按路径读取得到空字体, 文字引擎 minikin 在 minikin::Font::prepareFont 里空指针闪退。
//
// 做法 (与社区字体预加载模块 RikkaW/FontLoader、JingMatrix/FontLoader、YuleBest/FontMM 相同):
//   在 preAppSpecialize 阶段, 进程刚从 zygote fork 出来, 还带着 zygote 的挂载视图, 此时调用
//   android.graphics.Typeface.nativeWarmUpCache(路径)。系统会把字体文件映射进一个按路径索引、
//   在整个进程生命周期内保留的缓存。之后挂载被还原也不影响已经映射进来的数据, 按路径加载时
//   直接命中缓存。预热只做映射, 不把文件读进内存, 所以每个进程的代价是几次系统调用。
//
// 约束:
//   Zygisk 用自己的加载器装载本库, 只从系统库目录解析依赖, 所以不能依赖 libc++_shared,
//   也不能引用它提供的 __cxa_guard_* (编译选项因此关闭了线程安全静态初始化, 见 build.sh)。
//   本库不挂任何钩子, 回调结束后请求 Zygisk 把自己卸载。

#include <android/log.h>
#include <errno.h>
#include <jni.h>
#include <string.h>
#include <unistd.h>

#include "zygisk.hpp"

namespace {

constexpr char kLogTag[] = "SFProPreload";

// 需要预热的字体文件 (系统路径)。由 build.sh 根据 module/system/fonts/ 的内容生成,
// 与模块真正放进 /system/fonts 的文件一一对应。
#include "font_paths.inc"

using zygisk::Api;
using zygisk::AppSpecializeArgs;
using zygisk::ServerSpecializeArgs;

constexpr size_t kFontPathCount = sizeof(kFontPaths) / sizeof(kFontPaths[0]);

// 返回 1 表示已预热, 0 表示文件不存在而跳过, -1 表示调用失败。
int WarmUpOne(JNIEnv* env, jclass typeface_class, jmethodID warm_up, const char* path) {
    // 只预热此刻真实存在的文件。不存在说明挂载本身有问题, 预热也无从谈起。
    if (access(path, F_OK) != 0) {
        __android_log_print(ANDROID_LOG_WARN, kLogTag, "skip %s: %s", path, strerror(errno));
        return 0;
    }

    jstring jpath = env->NewStringUTF(path);
    if (jpath == nullptr) {
        __android_log_print(ANDROID_LOG_ERROR, kLogTag, "cannot build string for %s", path);
        env->ExceptionClear();
        return -1;
    }
    env->CallStaticVoidMethod(typeface_class, warm_up, jpath);
    env->DeleteLocalRef(jpath);
    if (env->ExceptionCheck()) {
        __android_log_print(ANDROID_LOG_ERROR, kLogTag, "warm-up failed: %s", path);
        env->ExceptionDescribe();
        env->ExceptionClear();
        return -1;
    }
    return 1;
}

// 返回已预热的文件个数, 找不到类或方法时返回 -1。
int WarmUpAllFonts(JNIEnv* env) {
    jclass typeface_class = env->FindClass("android/graphics/Typeface");
    if (typeface_class == nullptr) {
        __android_log_print(ANDROID_LOG_ERROR, kLogTag, "android.graphics.Typeface not found");
        env->ExceptionClear();
        return -1;
    }
    jmethodID warm_up = env->GetStaticMethodID(typeface_class, "nativeWarmUpCache", "(Ljava/lang/String;)V");
    if (warm_up == nullptr) {
        __android_log_print(ANDROID_LOG_ERROR, kLogTag,
                            "Typeface.nativeWarmUpCache not found, unsupported system version");
        env->ExceptionClear();
        env->DeleteLocalRef(typeface_class);
        return -1;
    }

    int warmed = 0;
    for (size_t i = 0; i < kFontPathCount; ++i) {
        if (WarmUpOne(env, typeface_class, warm_up, kFontPaths[i]) > 0) {
            ++warmed;
        }
    }
    env->DeleteLocalRef(typeface_class);
    return warmed;
}

class FontPreloadModule : public zygisk::ModuleBase {
public:
    void onLoad(Api* api, JNIEnv* env) override {
        api_ = api;
        env_ = env;
    }

    // 进程刚 fork 出来、还没有还原挂载的时刻: 字体文件都在, 现在预热。
    // 对所有应用进程都做, 不按 uid 过滤: 哪些进程会被还原挂载由其他模块决定, 这里无从得知。
    void preAppSpecialize(AppSpecializeArgs* args) override {
        // 进程名只用于写日志。取不到就用固定文字, 不留下未处理的异常。
        jstring nice_name = args->nice_name;
        const char* name = nice_name == nullptr ? nullptr : env_->GetStringUTFChars(nice_name, nullptr);
        if (name == nullptr) {
            env_->ExceptionClear();
        }

        int warmed = WarmUpAllFonts(env_);
        bool complete = warmed >= 0 && static_cast<size_t>(warmed) == kFontPathCount;
        __android_log_print(complete ? ANDROID_LOG_DEBUG : ANDROID_LOG_WARN, kLogTag,
                            "warmed %d of %zu font files for %s", warmed, kFontPathCount,
                            name != nullptr ? name : "(unknown)");

        if (name != nullptr) {
            env_->ReleaseStringUTFChars(nice_name, name);
        }
        // 本库只做一次性预热, 不留任何钩子, 可以安全卸载。
        api_->setOption(zygisk::Option::DLCLOSE_MODULE_LIBRARY);
    }

    // system_server 自己的字体是从文件整块读进内存的, 不走按路径懒加载, 不需要预热。
    void preServerSpecialize(ServerSpecializeArgs* /*args*/) override {
        api_->setOption(zygisk::Option::DLCLOSE_MODULE_LIBRARY);
    }

private:
    Api* api_ = nullptr;
    JNIEnv* env_ = nullptr;
};

}  // namespace

REGISTER_ZYGISK_MODULE(FontPreloadModule)
