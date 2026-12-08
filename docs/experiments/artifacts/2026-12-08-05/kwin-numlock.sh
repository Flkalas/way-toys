# 2026-12-08: Wayland 로그인 후 NumLock 이 꺼져 있던 문제 우회.
# KWin 6.3.6 은 kcminputrc [Keyboard] NumLock 을 시작 시 한 번만 적용한다
# (src/xkb.cpp s_startup). 이 변수가 있으면 keymap 을 다시 읽을 때마다(fcitx5 가
# 로그인 직후 kxkbrc 를 고쳐 다시 읽게 하는 경우 포함) 설정값(켜기)을 다시 적용한다.
# 부작용: 이후 keymap 재적재 때마다 NumLock 켜짐·CapsLock 꺼짐. 디버그용 변수다.
export KWIN_FORCE_NUM_LOCK_EVALUATION=1
