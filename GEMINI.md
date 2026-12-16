# GEMINI.md

Gemini CLI가 이 저장소에서 **기술 원리 설명 릴스**를 만들 때 따르는 작업 지침이다.
사용자가 "○○ 원리로 릴스 만들어 줘"처럼 주제를 한두 줄로 주면, 묻지 않고 완성 MP4까지 만든 뒤 보고한다.
뉴스 카드 작업(RSS → 카드 → Instagram)은 이 문서가 아니라 `RUN.md`를 따른다.

답변, 대본, 보고는 모두 한국어로 한다.

## 사람용: 시작하는 법

```bash
git clone https://github.com/plt8172/Semifeed && cd Semifeed
git checkout claude/project-thread-30p3z4          # 릴스 파이프라인이 있는 브랜치 (main에 합쳐지기 전까지)
python -m venv .venv && source .venv/bin/activate  # 윈도: .venv\Scripts\activate
pip install -r reels/requirements.txt
python -m playwright install chromium
# ffmpeg(libx264 포함)이 PATH에 있어야 한다. 구글 TTS를 쓰려면 GOOGLE_TTS_API_KEY를 환경 변수로 넣는다
gemini                                             # 저장소 맨 위에서 실행해야 이 문서를 읽는다
```

첫 마디 예: `반도체 공정에서 EUV가 왜 필요한지 릴스 만들어 줘. 브랜치 reels/euv에서 작업해.`
`/memory show`로 이 문서와 아래 두 문서가 들어왔는지 볼 수 있다.

## 먼저 읽을 것 (자동으로 함께 들어온다)

절차와 품질 기준은 아래 두 문서가 정본이다. 이 문서는 Gemini가 특히 지킬 것만 덧붙인다. 둘이 다르면 아래 두 문서를 따른다.

@./reels/AGENTS.md

@./reels/GUIDE.md

작업을 시작하기 전에 완성 예시 두 편을 `read_file`로 끝까지 읽는다. 새 에피소드는 이 수준과 말투를 맞춘다.

- `reels/episodes/vocoding/` (챕터형): `brief.md`, `script.md`, `episode.json`, `stage.html`, `make_audio.py`
- `reels/episodes/timer-interrupt/` (실험형): 같은 파일들

## Gemini가 특히 지킬 것

### 1. 사실은 찾아서 확인하고 출처를 남긴다

- 대본에 들어가는 수치·사실은 모두 `google_web_search`나 `web_fetch`로 확인하고, `brief.md`의 근거 자료에 URL과 함께 적는다.
- 기억으로만 아는 수치는 쓰지 않는다. 확인하지 못한 것은 `brief.md`에 "확인 필요"로 적고 대본에서 뺀다.
- 숫자가 등장하는 그림은 brief.md의 수치에서 계산해서 그린다. 그럴듯해 보이는 숫자를 지어내지 않는다.

### 2. 말투: 친근한 해요체, 사람이 하는 말

이 시리즈에서 가장 많이 받은 지적은 "대사가 AI 같다"이다. GUIDE.md의 "말투"를 그대로 지키고, 아래 말투는 특히 쓰지 않는다.

- 발표·방송 말투: "여러분", "~입니다", "~습니다", "자, 그럼", "오늘은 ~에 대해", "~해 보겠습니다", "궁금하지 않으세요?", "알고 계셨나요?", "상상해 보세요", "비밀은 바로", "흥미롭게도", "마법 같은"
- 느낌표, 이모지, 따옴표로 단어 꾸미기, "첫째·둘째" 같은 나열
- 줄마다 같은 길이, 같은 구조로 끝나는 문장

대본을 쓴 뒤 `vocoding/script.md`의 나레이션과 나란히 놓고 소리 내어 읽듯이 비교한다. 그 글보다 딱딱하면 다시 쓴다.
`reel.py check`의 말투 경고는 모두 고친다. 경고가 없어도 끝이 아니다.

### 3. 눈으로 확인한다

- `reel.py preview`가 만든 `build/preview.png`와 `reel.py frames`의 JPG는 `read_file`로 직접 열어 본다. Gemini는 이미지를 볼 수 있다.
- 열어 보지 않은 화면을 "확인했다"고 쓰지 않는다. 글자 겹침, 잘림, 빈 화면, 70~1010 / 430~1250 밖으로 나간 그림을 찾아서 고친다.
- 받아쓰기(`reel.py listen`)를 돌리지 못했으면 보고에 "소리 확인 못 함"이라고 적는다.

### 4. 무대는 시간 t만으로 그린다

- 같은 t에는 항상 같은 화면이어야 한다. `Math.random()`, `Date.now()`, `requestAnimationFrame`, CSS 애니메이션·트랜지션, `setTimeout`을 쓰지 않는다.
- 무작위가 필요하면 고정 시드로 값을 미리 만들어 배열에 담아 쓴다.
- 시뮬레이션은 t=0부터 t까지 고정 간격으로 다시 계산하거나, 시작할 때 한 번 미리 계산해 표로 둔다.

### 5. 손대는 범위

- 새 에피소드 폴더 `reels/episodes/<slug>/` 안의 파일만 만들고 고친다.
- `reels/reel.py`, `reels/kit/`, 다른 에피소드, 이 문서, `reels/AGENTS.md`, `reels/GUIDE.md`는 고치지 않는다. 고쳐야 할 것 같으면 고치지 말고 보고에 이유를 적는다.
- 명령이 실패하면 원인을 고쳐 다시 돌린다. 같은 오류가 세 번 나면 멈추고, 오류 내용을 그대로 보고한다. 실패를 성공처럼 쓰지 않는다.

### 6. 운영체제

- 문서의 `python3`는 윈도에서 `python`(또는 `py`)으로 바꿔 쓴다. 가상환경을 켰다면 어디서나 `python`이면 된다.
- `reel.py setup`(TTS 모델 약 130MB), `reel.py setup asr`(받아쓰기 약 640MB)은 처음 한 번만 돌린다. 이미 `reels/.models/`가 있으면 건너뛴다.
- ffmpeg에 `libx264`가 없으면 렌더가 안 된다. 그때는 멈추고 사용자에게 설치를 부탁한다.

### 7. Git

- 사용자가 브랜치를 정하지 않았으면 `reels/<slug>` 브랜치를 새로 만들어 거기에만 커밋한다.
- **main에는 커밋하거나 push하지 않는다.** main에 push하면 Cloudflare Worker 배포와 매일 도는 카드 작업이 함께 움직인다.
- 커밋하는 파일은 `brief.md`, `script.md`, `episode.json`, `stage.html`, `make_audio.py`, `audio/`, `media/`뿐이다. `build/`, `out/`, `.models/`, `.venv/`, 키가 든 파일은 커밋하지 않는다.
- push는 사용자가 하라고 할 때만 한다.

### 8. 생성 그림·영상 (Nano Banana, Veo)

쓰는 곳과 규칙은 `reels/AGENTS.md`의 "생성 그림·영상"을 따른다. Gemini CLI는 이것들을 직접 만들지 않는다(API는 유료다). 사용자가 Gemini 앱(gemini.google.com)에서 만든다.

1. 대본을 쓴 뒤, 생성 장면이 정말 도움이 되는 곳이 있는지 본다. 없으면 이 절을 건너뛴다. 있어도 두 개까지.
2. `reels/episodes/<slug>/media/prompts.md`에 장면마다 아래를 적는다.
   - 저장할 파일 이름(`media/hook.mp4`, `media/wafer.png`)과 `episode.json`에서 쓸 이름
   - 도구: 영상은 Gemini 앱의 "동영상"(Veo, 한 번에 약 8초), 그림은 "이미지"(Nano Banana)
   - 영어 프롬프트 한 단락. 항상 넣을 것: `vertical 9:16`, `no text, no letters, no logos`, `dark background close to #07080c`, `realistic, soft low-key light`, 영상이면 `slow steady camera move, single continuous shot`
   - 그 장면이 나오는 줄 id와 화면에 머무는 시간
3. 사용자에게 프롬프트를 보여 주고 "만들어서 `media/`에 저장하면 이어서 하겠다"고 말한 뒤 기다린다. 이 절에서만은 묻고 기다려도 된다.
4. 파일이 들어오면 `read_file`로 열어(영상은 `reel.py frames`로 몇 장 찍어서) 글자·로고·이상한 손 모양이 없는지 본다. 있으면 다시 만들어 달라고 한다.
5. `episode.json`의 `media`에 넣고 무대에서 `R.media`로 그린다. 그 뒤는 평소처럼 검수하고 build한다.

알아 둘 것: 한국의 AI Pro 요금제에서는 Gemini 앱이 만든 그림·영상에 보이는 워터마크가 항상 붙는다(끌 수 있는 것은 AI Ultra뿐). 지우거나 가리려고 자르지 않는다.
Veo 영상에는 소리도 들어 있지만 릴스에서는 쓰지 않는다. 영상 생성은 사용량을 많이 먹으므로 한 장면에 두세 번 안에 고른다.

## 보고 형식

끝나면 아래 순서로 짧게 보고한다. 릴스는 사용자가 직접 올리므로, 올리기 직전 확인에 필요한 것만 쓴다.

1. MP4 경로(`reels/episodes/<slug>/out/<slug>.mp4`)와 길이(초)
2. 고른 형식과 훅 문장 (훅 후보 3개 중 이것을 고른 이유 한 줄)
3. 사용한 TTS(구글/내장/무음)와 목소리
4. 확인한 것: 사실 출처 개수, preview·frames를 열어 본 장 수, `listen` 결과
5. 확인하지 못한 것과 단순화한 부분
