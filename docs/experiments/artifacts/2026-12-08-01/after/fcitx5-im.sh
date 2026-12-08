# startplasma 이 세션 시작 전에 source 한다.
# Wayland: KWin(kwinrc [Wayland] InputMethod)이 fcitx5 를 띄우므로 GTK/QT IM 모듈을
#          강제하지 않는다. linger 로 살아남은 systemd 사용자 매니저에 X11 세션 값이
#          남아 있을 수 있어 그쪽도 지운다.
# X11:     기존처럼 fcitx 모듈을 지정한다.
export XMODIFIERS=@im=fcitx
if [ "$XDG_SESSION_TYPE" = wayland ]; then
    unset GTK_IM_MODULE QT_IM_MODULE CLUTTER_IM_MODULE
    export QT_IM_MODULES="wayland;fcitx"
    systemctl --user unset-environment GTK_IM_MODULE QT_IM_MODULE CLUTTER_IM_MODULE 2>/dev/null || true
else
    export GTK_IM_MODULE=fcitx QT_IM_MODULE=fcitx
    unset QT_IM_MODULES
    systemctl --user unset-environment QT_IM_MODULES 2>/dev/null || true
fi
