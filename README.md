# Pixel Asset Maker

원본 이미지를 45° yaw / 30° elevation 아이소메트릭 픽셀 게임 에셋으로 변환하고, 타일 접지·투영·색상·알파를 검증하는 에이전틱 하네스입니다.

![검증된 화분 에셋과 타일 가이드](assets/pixel/image-v3/64-to-112/preview-grid.png)

## 주요 규칙

- 카메라: orthographic yaw 45°, elevation 30°
- 화면 바닥축: ±26.565°의 2:1 픽셀 계단
- 타일: 32×16 또는 64×32
- 점유 형태: `1x1`, `2x1`, `1x2`, `2x2`
- 출력 프로필: 32, 48, 64px 이상
- 팔레트: 투명색을 제외한 공유 16색
- 알파: 0 또는 255만 허용
- 바닥 점유율: 타일 폭·깊이의 85~95%, 목표 90%
- 접지: 타일 사이드를 넘지 않는 범위에서 스프라이트를 최대한 아래로 배치
- 루프: 최대 5회 후보를 비교하고 점수가 개선된 후보만 유지

전체 정책은 [`.harness/guardrails.yaml`](.harness/guardrails.yaml)에 정의되어 있습니다.

## 요구 사항

- Python 3.10 이상
- [Pillow](https://pillow.readthedocs.io/)
- 이미지 후보를 생성할 수 있는 에이전트 또는 이미지 생성 도구

Pillow가 없다면 다음과 같이 설치합니다.

```bash
python3 -m pip install Pillow
```

## 빠른 사용법

원본 이미지를 `assets/raw/`에 놓고 에이전트에게 다음 명령을 요청합니다.

```text
/pixel-generate assets/raw/image.png
```

점유 형태를 명시하려면 다음처럼 호출합니다.

```text
/pixel-generate assets/raw/building.png --footprint 2x2 --sizes 32,48,64
```

`/pixel-generate`는 셸 실행 파일이 아니라 [`.harness/commands/pixel-generate.md`](.harness/commands/pixel-generate.md)에 정의된 에이전트 명령 프로토콜입니다. 에이전트는 [`SKILL.md`](.harness/skills/pixel-generate/SKILL.md)의 생성·검증·재시도 절차를 따릅니다.

기본값은 다음과 같습니다.

| 옵션 | 기본값 |
| --- | --- |
| `--footprint` | `auto` — 고립된 오브젝트는 보수적으로 `1x1` |
| `--sizes` | `32,48,64` |
| `--max-attempts` | `5` |
| 최종 출력 | `assets/pixel/<원본명>[-vN]/` |

원본 비율과 타일 점유율을 함께 보존할 공간이 부족하면 캔버스는 16px 단위로 확장됩니다. 예제 화분의 32/48/64 요청은 실제로 64/64/112px 캔버스로 생성됩니다.

## 수동 워크플로우

에이전트 명령 없이 결정적 하네스 단계를 직접 실행할 수도 있습니다.

### 1. 타일과 projection-cage 생성

```bash
python3 .harness/skills/pixel-generate/scripts/pixel_harness.py guides
```

생성 위치는 `assets/pixel/guides/`입니다. 두 타일 크기와 네 점유 형태에 대한 평면 가이드 및 projection-cage가 생성됩니다.

### 2. 원본 검사

```bash
python3 .harness/skills/pixel-generate/scripts/pixel_harness.py \
  inspect assets/raw/image.png
```

크기, 모드, 해시, 대표 색상과 자동 점유 형태가 JSON으로 출력됩니다.

### 3. 이미지 후보 준비

원본과 해당 `*-cage.png`를 참조하여 다음 조건으로 큰 후보 이미지를 생성합니다.

- orthographic yaw 45°, elevation 30°
- 좌우 면이 균형적으로 보이는 구도
- 수직축은 화면 수직, 바닥축은 2:1 계단
- 완전한 단색 `#ff00ff` 배경
- 바닥·그림자·문자·워터마크 없음

Codex의 `imagegen` 스킬을 사용하는 경우 설치된 헬퍼로 크로마키를 제거합니다.

```bash
python "${CODEX_HOME:-$HOME/.codex}/skills/.system/imagegen/scripts/remove_chroma_key.py" \
  --input candidate.png \
  --out candidate-alpha.png \
  --auto-key border \
  --soft-matte \
  --transparent-threshold 12 \
  --opaque-threshold 220 \
  --despill
```

다른 환경에서는 동일하게 투명 배경의 RGBA PNG를 준비하면 됩니다.

### 4. 픽셀화·결정적 검증·스테이징

```bash
python3 .harness/skills/pixel-generate/scripts/pixel_harness.py finalize \
  assets/raw/image.png \
  candidate-alpha.png \
  --footprint auto \
  --sizes 32,48,64 \
  --attempt 1
```

통과한 후보도 즉시 최종 에셋으로 게시되지 않습니다. 출력 JSON의 `staged_dir` 아래에 다음 자료가 생성됩니다.

- `sprite.png`: 실제 게임용 투명 스프라이트
- `preview-grid.png`: 타일·접지 마스크 합성 미리보기
- `ground-footprint.png`: 바닥 투영 마스크
- `validation.json`: 프로필별 검사 결과
- `palette.png`: 공유 16색 팔레트
- `manifest.json`: 전체 실행·투영·점수 메타데이터

### 5. 미리보기 확인 및 승격

모든 `preview-grid.png`에서 다음을 확인합니다.

- 구도가 yaw 45° / elevation 30°로 보이는가
- 오브젝트가 원본의 실루엣·재질·주요 색상을 유지하는가
- 바닥 투영이 타일의 85~95%를 차지하는가
- 빨간 오버플로 픽셀이 없는가
- 스프라이트가 사이드를 넘지 않으면서 타일 최하단에 최대한 가까운가

확인 후 최종 프롬프트와 관측 각도를 기록해 승격합니다.

```bash
python3 .harness/skills/pixel-generate/scripts/pixel_harness.py approve \
  .harness/runs/<run-id>/candidate-output \
  --prompt-file final-prompt.txt \
  --projection-pass \
  --observed-yaw 45 \
  --observed-elevation 30
```

승격된 결과는 `assets/pixel/<원본명>/`에 저장됩니다. 같은 이름이 있으면 기존 결과를 덮어쓰지 않고 `-v2`, `-v3`가 붙습니다.

## 실패 및 재생성 루프

`finalize`가 실패하면 `.harness/runs/<run-id>/`의 `validation.json`과 `result.json`을 확인합니다. 다음 우선순위로 점수가 비교됩니다.

1. 투영 시각 검토 실패
2. 하드 가드레일 실패 수
3. 90% 바닥 점유율과의 거리
4. 바닥 중심 오차
5. 추가로 안전하게 내릴 수 있는 픽셀 수
6. 타일 최하단과의 간격
7. 타일 오버플로
8. 알파·팔레트·고립 픽셀 위반

다음 시도에서는 카메라 구도, 스케일, 크롭 또는 앵커 중 한 항목만 변경합니다. 이전보다 점수가 낮아진 후보만 유지하고 최대 5회 후에도 통과하지 못하면 최종 에셋으로 승격하지 않습니다.

## 폴더 구조

```text
.harness/
├── commands/pixel-generate.md
├── guardrails.yaml
├── runs/
├── skills/pixel-generate/
│   ├── SKILL.md
│   ├── references/validation.md
│   └── scripts/pixel_harness.py
└── tests/test_pixel_harness.py

assets/
├── raw/                    # 입력 원본
├── generated/              # 이전/비교 생성물
└── pixel/
    ├── guides/             # 타일 및 projection-cage
    └── <원본명>[-vN]/      # 승인된 에셋 세트
```

## 테스트

```bash
PYTHONDONTWRITEBYTECODE=1 \
python3 -m unittest discover -s .harness/tests -v
```

테스트는 2:1 타일 형상, 45°/30° 투영, 점유율 경계, 캔버스 확장, 최대 안전 하향 접지, 16색·알파·오버플로 실패 및 스테이징/승격 흐름을 검사합니다.

## 참고 자료

- [CLIP STUDIO — 아이소메트릭 픽셀 아트](https://tips.clip-studio.com/ko-kr/articles/4969)
- [CLIP STUDIO ASSETS — Long Lines](https://assets.clip-studio.com/en-us/detail?id=1843207)
- [karpathy/autoresearch](https://github.com/karpathy/autoresearch)
