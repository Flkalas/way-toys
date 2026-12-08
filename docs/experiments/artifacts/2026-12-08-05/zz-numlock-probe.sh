# 2026-12-08: NumLock 원인 확인용 임시 기록. 로그인 후 1~30초 LED 상태를 남긴다.
# 확인이 끝나면 이 파일을 지운다.
(
    for t in 1 3 5 10 30; do
        sleep $([ $t = 1 ] && echo 1 || echo $((t - ${last:-1})))
        last=$t
        printf '%s +%ss led=%s kxkbrc=%s\n' "$(date +%T.%N)" "$t" \
            "$(cat /sys/class/leds/input*::numlock/brightness 2>/dev/null | tr '\n' ' ')" \
            "$(stat -c %y "$HOME/.config/kxkbrc" 2>/dev/null)"
    done >> "$HOME/.local/state/numlock-login.log" 2>&1
) &
