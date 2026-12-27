# 영역 캡처

**Meta(Windows 키)+Shift+S**를 누르고 영역을 드래그한다. 마우스를 놓으면 선택한 부분이 PNG 이미지로 클립보드에 복사된다. 이미지 붙여넣기를 지원하는 앱에서 **Ctrl+V**로 붙여넣는다. **Esc 또는 오른쪽 클릭**은 취소하며 기존 클립보드를 유지한다.

## PNG 자동 저장

**PNG 자동 저장은 기본으로 켜져 있다.** 마우스를 놓으면 즉시 클립보드에 복사하고 같은 PNG를 파일로 저장한다. 클립보드에만 복사하려면 **설정 → 캡처 → 클립보드에 복사할 때 PNG 자동 저장**을 끈다. Esc, 오른쪽 클릭이나 `--check`로는 파일을 만들지 않는다.

- 기본 위치는 시스템 사진 폴더 아래 `Screenshots`다. XDG 사진 폴더가 지정되지 않았으면 `~/Pictures/Screenshots`를 사용한다. 첫 저장 시 필요한 폴더를 만든다.
- **폴더 변경…**에서 다른 폴더를 고르거나 **기본값 복원**을 누르면 다음 캡처부터 적용된다. 자동 저장을 꺼도 선택한 폴더와 기존 파일은 유지된다.
- 파일 이름은 현지 시각을 사용한다. 같은 초에 두 번 찍으면 `2026-12-27_16-32-23.png`, `2026-12-27_16-32-23_2.png` 순으로 저장한다. 기존 파일은 덮어쓰지 않는다.
- 저장이 실패해도 복사한 이미지를 붙여넣을 수 있다. 복사만 실패하면 알림에 저장한 파일 경로를 표시한다. 실패가 있으면 실행 파일은 종료 코드 1을 반환한다.

[Waytoys 클립보드 기록](paste.ko.md)은 독립적으로 동작한다. 기록 수집이 꺼져 있어도 파일을 저장할 수 있고, 최근 기록을 지워도 PNG 파일은 남는다. KDE 클립보드 관리자의 기록 정책은 별도로 적용된다.

자동 저장 설정은 `$XDG_CONFIG_HOME/waytoys/capture.json`에 보관한다. 기본 경로는 `~/.config/waytoys/capture.json`이다. 실행기가 `--app-config-dir`로 시작했다면 실행 중에는 단축키와 트레이, 설정 창 모두 해당 디렉터리의 `capture.json`을 사용한다. 설정 파일이나 `auto_save` 항목이 없으면 자동 저장을 켠다. 기존에 `false`로 저장한 값과 선택한 폴더는 유지된다. 설정이 손상되면 원본을 보존하고 복사만 시도한다. 파일을 복구한 뒤 **캡처 설정 다시 읽기**를 누른다.

## 설치

Debian 13 / KWin 6.3.6의 Wayland와 격리된 X11 세션에서 검증했다. 로그인한 데스크톱 사용자의 터미널에서 저장소 루트를 작업 디렉터리로 사용한다. 기존 Rust/Wayland 빌드 의존성에 더해 실행 시 Wayland는 `wl-clipboard`, X11은 `xclip`, 설치 시 Python D-Bus와 KDE의 `kbuildsycoca6`가 필요하다. 저장 폴더 선택 창에는 `kdialog`를 사용한다.

```bash
sudo apt-get install wl-clipboard xclip python3-dbus kdialog
cargo build --workspace --locked
sh scripts/install-capture.sh --shortcut
./target/debug/waytoys-capture --check
```

X11에서는 XRandR 화면의 루트 픽셀을 직접 가져온다. 직접 실행에는 KWin 화면 획득 권한 등록이 필요하지 않으며, 단축키를 사용하려면 아래 설치를 수행한다. [X11 좌표와 지원 범위](x11.ko.md)를 참고한다.

설치는 사용자 경로 `~/.local/share/applications/org.waytoys.Capture.desktop`에 실행 파일과 KWin 화면 획득 인터페이스 권한을 등록한다. `sudo`로 설치 스크립트를 실행하지 않는다. 실행 파일 경로를 바꾸거나 release 빌드를 사용하면 다시 등록한다.

```bash
cargo build --workspace --release --locked
sh scripts/install-capture.sh --binary "$PWD/target/release/waytoys-capture" --shortcut
```

설정·실행기의 캡처 버튼은 자신의 실행 파일과 같은 디렉터리에 있는 `waytoys-capture`를 실행하므로, release 실행 시 설정·실행기도 같은 빌드를 사용한다. Wayland에서는 KWin의 화면 획득 권한 검사를 따르며 등록하지 않은 다른 경로의 실행 파일은 화면 획득이 거부된다.

`--shortcut`은 Spectacle이 사용하던 **Meta+Shift+S만** Waytoys로 옮기고 PrintScreen은 보존한다. 다른 앱과 충돌하면 변경하지 않고 오류를 낸다. 기존 할당은 `$XDG_STATE_HOME/waytoys/capture-shortcut.json`(기본 `~/.local/state/waytoys/`)에 기록한다. KDE 시스템 설정의 단축키에서 이후 변경할 수 있다. 이전 할당으로 복구하려면 다음을 실행한다.

```bash
sh scripts/install-capture.sh --restore-shortcut
```

단축키 할당 전에 [KDE의 데스크톱 항목 등록](experiments/2026-12-27-19.md)을 확인한다. 최대 5초 안에 인식되지 않으면 기존 단축키를 변경하지 않는다. [X11에서 키 서버 재시작과 복구를 검증했다](experiments/2026-12-27-19.md).

복구는 설치 후 사용자가 단축키를 바꾸지 않았을 때만 적용하며, 기록 파일을 보관용 이름으로 옮긴다. 실행 파일 등록은 유지한다. `--shortcut` 없이 설치하면 단축키를 변경하지 않는다.

## 시작 경로와 동작

- **Meta+Shift+S**: 설정 창이나 Waytoys 실행기가 꺼져 있어도 시작한다.
- **트레이 → 영역 캡처** 또는 `./target/debug/waytoys --capture`: 실행 중인 Waytoys를 통해 시작한다.
- **설정 → 캡처 → 영역 캡처 시작**: 저장 후 설정 창을 닫고 시작한다. 설정은 트레이에서 다시 연다.
- `./target/debug/waytoys-capture`: 직접 실행한다.
- `./target/debug/waytoys-capture --check`는 화면 획득과 모니터 정보를 확인하고 종료한다. 영역 선택, 클립보드 변경, 파일 저장을 건너뛴다.

시작할 때 각 화면의 정지 이미지를 가져오고 선택 영역 밖을 어둡게 표시한다. 결과에는 어두운 효과·테두리·마우스 포인터가 포함되지 않는다. 역방향 드래그와 모니터를 넘는 선택을 지원한다. 한 화면 안에서는 원본 물리 픽셀을 그대로 잘라낸다. 배율이 다른 여러 화면을 선택하면 가장 높은 픽셀 밀도로 합성하며 낮은 배율의 화면은 최근접 보간으로 확대한다. 모니터 사이의 빈 공간은 투명하게 처리한다.

잠긴 화면에서는 캡처를 시작하지 않는다. 선택 중 잠금·화면 구성 변경·포커스 상실·종료 신호가 발생하면 취소한다. 중복 호출은 새 선택 창을 만들지 않는다. Waytoys가 실행 중이면 캡처하는 동안 Zones 드래그 처리를 멈추고 종료 후 복구한다.

영역 선택 프로그램은 복사 후 종료한다. 클립보드 데이터를 제공하는 Wayland의 `wl-copy` 또는 X11의 `xclip`은 별도의 사용자 scope에 남아 Waytoys 종료 후에도 붙여넣을 수 있게 한다. 새 클립보드 소유자가 생기면 이전 소유자는 종료한다. 이는 선택 오버레이가 계속 실행되는 것과 구분된다.

Windows의 PVE 웹 콘솔에서는 호스트가 같은 Windows+Shift+S 조합을 먼저 처리할 수 있다. 그런 경우 VM의 설정 버튼이나 트레이에서 캡처를 시작한다. VM에 키를 직접 전달하는 QMP 테스트는 통과했지만 Windows 브라우저를 통한 이 단축키 전달은 이번에 검증하지 않았다.

구현·실제 입력·붙여넣기·배율·수명 검증과 실행 기록은 [26회차](experiments/2026-10-31-26.md)에 있다.

X11 구현·실제 선택·Qt 붙여넣기·두 모니터 합성 검증은 [2026-11-03-08](experiments/2026-11-03-08.md)에 기록한다. X11에서는 [마우스 버튼을 놓을 때도 화면 구성을 다시 확인](experiments/2026-12-27-31.md)한다. 드래그 중 모니터가 사라지면 이전 화면을 복사하지 않는다.

자동 저장과 폴더 선택은 [릴리스 설정 창과 Wayland 시험](experiments/2026-12-27-03.md), [X11 재시험](experiments/2026-12-27-04.md)에 기록했다. [자동 저장 기본값 변경 시험](experiments/2026-12-27-05.md)에서 새 기본값과 기존 꺼짐 설정 유지를 확인했다.
