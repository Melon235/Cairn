#!/bin/sh
set -eu
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin HOME=/root LANG=C
/bin/busybox --install -s /bin
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t tmpfs tmpfs /run
mkdir -p /dev/shm
mount -t tmpfs tmpfs /dev/shm
stty -F /dev/ttyS0 -echo -ixon -opost
exec </dev/ttyS0 >/dev/ttyS0 2>&1
insmod /virtio.ko
for n in 1 2 3 4 5; do [ -b /dev/vda ] && break; sleep 1; done
test -b /dev/vda
test "$(ls /sys/class/net)" = lo
boot=$(cat /proc/sys/kernel/random/boot_id)
echo "P20 READY $(uname -r) $boot"

role=$(sed -n 's/.* p20=\([a-z]*\).*/\1/p' /proc/cmdline)
case "$role" in
    origin|destination) ;;
    *) exit 2 ;;
esac
if [ "$role" = destination ]; then
    read -r verb requested
    [ "$verb" = APPLY ] && [ "$requested" = "$boot" ] || exit 2
fi
mkdir -p /home/worker /srv/pg /srv/ipc
chown worker:worker /home/worker /dev/vda
chown postgres:postgres /srv/pg /srv/ipc
chmod 700 /srv/pg /home/worker
chmod 600 /dev/vda
chmod 755 /srv/ipc
export PATH=/app/bin:/usr/local/bin:/usr/bin:/bin:/sbin LANG=C TZ=UTC
echo P20 SETUP
if ! su postgres -s /bin/sh -c "initdb -D /srv/pg -U worker --encoding=UTF8 --locale=C --auth-local=peer --auth-host=reject" >/tmp/created 2>&1; then
    echo P20 STOP INIT
    poweroff -f
fi
if ! su postgres -s /bin/sh -c "pg_ctl -w -D /srv/pg -l /srv/pg/log -o \"-k /srv/ipc -h '' -c jit=off -c shared_buffers=16MB -c max_connections=12\" start" >/tmp/started 2>&1; then
    echo P20 STOP CLUSTER
    poweroff -f
fi
echo P20 DATABASE
if su worker -s /bin/sh -c "cd /home/worker && /app/bin/python -IB /test.py $role"; then
    su postgres -s /bin/sh -c "pg_ctl -w -D /srv/pg stop" >/tmp/stopped 2>&1
    sync
    echo P20 COMPLETE
else
    echo P20 STOP CHECK
fi
poweroff -f
