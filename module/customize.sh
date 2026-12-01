#!/system/bin/sh
# KernelSU's installer extracts the whole zip (everything except META-INF) and sets permissions
# before running this file. That only holds while this file does not contain the SKIPUNZIP=1
# line, so do not add that line: with it the installer extracts nothing and the module would
# be installed without its fonts and without the Zygisk library.
ui_print "- SF Pro Latin, PingFang CJK, iOS Emoji (what iOS draws as an emoji is an emoji): magic mount"
ui_print "- Zygisk font preloader: zygisk/arm64-v8a.so"
ui_print "- Requires kernel_umount OFF (ksud feature set kernel_umount 0)"
ui_print "- Installed. Reboot to apply."
