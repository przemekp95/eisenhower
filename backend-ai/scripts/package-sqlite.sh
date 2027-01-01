#!/bin/sh
set -e
mkdir -p /pkg/usr/lib
install -m 755 /sqlite.so /pkg/usr/lib/libsqlite3.so.3.55.0
ln -s libsqlite3.so.3.55.0 /pkg/usr/lib/libsqlite3.so.0
# Build-only APK v2. The private key lives exclusively on the tmpfs mount.
. /usr/share/abuild/functions.sh
set -o pipefail
mkdir -p /out
cd /pkg
export SOURCE_DATE_EPOCH=1796601600
find . -mindepth 1 -printf '%P\0' | sort -z | apk_tar -T - >/data.tar
abuild-tar --hash --cut </data.tar >/hashed.tar
dd if=/dev/zero bs=512 count=2 >>/hashed.tar
gzip -n -9 </hashed.tar >/data.tar.gz
cat >.PKGINFO <<'PKG'
pkgname = sqlite-libs
pkgver = 3.55.0-r0
pkgdesc = Eisenhower SQLite build without FTS5
url = https://www.sqlite.org/
arch = x86_64
origin = sqlite
packager = Eisenhower
license = blessing
depend = so:libc.so.6
depend = so:libm.so.6
provides = so:libsqlite3.so.0=0
provides = eisenhower-sqlite-no-fts5=3.55.0-r0
PKG
echo "size = $(du -sk . | awk '{ print $1 * 1024 }')" >>.PKGINFO
echo "datahash = $(sha256sum /data.tar.gz | cut -d' ' -f1)" >>.PKGINFO
apk_tar --blocking-factor=1 .PKGINFO >/control.tar
cat /control.tar | abuild-tar --cut >/cut.tar
gzip -n -9 </cut.tar >/control.tar.gz
openssl genrsa -out /keys/sqlite.rsa 3072
openssl rsa -in /keys/sqlite.rsa -pubout -out /out/sqlite.rsa.pub
abuild-sign -k /keys/sqlite.rsa -p /out/sqlite.rsa.pub /control.tar.gz
name=$(sed -n 's/^pkgname = //p' .PKGINFO)
version=$(sed -n 's/^pkgver = //p' .PKGINFO)
cat /control.tar.gz /data.tar.gz >"/out/$name-$version.apk"
