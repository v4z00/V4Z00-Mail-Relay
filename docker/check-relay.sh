#!/bin/sh
set -eu
exec curl --fail --silent --max-time 2 http://127.0.0.1:8081/vip >/dev/null
