#!/system/bin/sh
# mmrs does not overlay /system_ext/etc/, so fonts_base.xml must be bound explicitly.
M=${0%/*}
sleep 2
nsenter -t 1 -m -- mount --bind "$M/system_ext/etc/fonts_base.xml" /system_ext/etc/fonts_base.xml && echo "$(date '+%F %T') bound fonts_base.xml" >> /data/local/tmp/sfpro_latin.log
exit 0
