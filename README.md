# DuoChessBot

DuoChessBot은 Windows에서 대국 창과 En Croissant 분석 창의 체스판을 화면으로 읽어 수를 동기화하는 개인 연습 도구입니다.

## 설치와 실행

1. Windows에 Python 3.11 이상을 설치합니다.
2. `설치.bat`으로 Python 의존성을 설치합니다.
3. 대국 창과 En Croissant를 연 뒤 `실행.bat`을 실행하고 두 체스판의 캡처 영역을 지정합니다.

자세한 설정은 [사용방법](사용방법.md)과 [Telegram 알림 및 제어](휴대폰_알림_사용방법.md)에 있습니다.

## 개발

- `vision_assets/`는 실행에 사용하는 화면 인식 템플릿입니다.
- `test_fixtures/`는 회귀 테스트용 캡처와 입력 데이터입니다.
- [검증 기록](docs/verification)은 이전 변경 사항과 실행 결과를 담고 있습니다.
- `settings.json`, `mobile_settings.json`, `mobile_stats.json`은 실행 환경에 따라 생성되는 로컬 파일입니다. 새 PC에서는 캡처 영역과 Telegram 연결을 다시 설정합니다.

Windows에서 회귀 테스트를 실행합니다.

```powershell
python -m unittest discover -p "test_*.py"
```
