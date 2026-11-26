# Culprit: 검증 가능하게 공정한 추리 재판을 위한 반례 유도형 LLM 합성 프레임워크

[English](README.md)

**Culprit**은 인터랙티브 추리 재판 게임을 위한 뉴로-심볼릭(Neuro-Symbolic) 사건 합성·검증 프레임워크입니다. 중립 콘텐츠 팩(지도 방 연결, 등장인물, 아이템, 보이스 시트)을 입력받아 LLM이 작성한 인과 설계도를 Answer Set Programming(ASP) 논리 프로그램으로 컴파일하고, **Clingo** 기반 계층형 **CEGIS**(Counterexample-Guided Inductive Synthesis) 루프로 반례를 수리한 뒤, 고정된 증명 구조 위에 수사 장면과 재판 대사를 렌더링합니다. 최종 실행 시에도 검증기와 **완전히 동일한 Clingo 판정 엔진**을 공유합니다.

> **언어 참고:** 핵심 엔진, 형식 의미론, 정적 분석기, CLI 및 기술 문서는 영어를 기본으로 제공합니다. 동봉된 중립 예시 팩(`content/sample`, `content/manor`)과 기본 컴파일러 대사 프롬프트는 현재 한국어 추리·수사 대사를 생성하도록 구성되어 있습니다.

---

## 왜 Culprit인가?

LLM으로 플레이 가능한 추리 사건을 생성하면 문장만 읽어서는 발견하기 어려운 논리·공정성 결함이 자주 발생합니다.

- **숨겨진 모순과 폭발 원리(Ex Falso)**: 사건 전제가 모순이면 어떤 주장이든 아무 증거로나 반박·증명되어 버립니다.
- **단독 은탄환과 얕은 추론**: 규칙이나 앞선 사실을 조합하지 않고 카드 한 장만으로 토론이 끝나 버립니다.
- **불공정한 트릭(미선언 전제)**: 플레이어가 토론 전에 본 적 없는 규칙 전제나 관찰 사실에 의존해 증명이 성립합니다.
- **빈 라운드와 비유일 결말**: 토론을 이겨도 무죄 가설이 전혀 줄지 않거나, 마지막 라운드 후에도 진범 외의 무죄 세계가 살아남습니다.
- **UI 사이드채널 누설**: 특정 단어 하나에만 `[동의]` 버튼이 노출되면 추론 없이도 정답 행동이 드러납니다.

Culprit은 추리 재판을 ASP 기반의 **형식 연역 프로그램**으로 모델링하고, 대사를 쓰기 전에 공정성 불변식을 정적으로 강제합니다.

---

## 전체 아키텍처

```mermaid
flowchart LR
    Pack["콘텐츠 팩<br/>(지도, 인물, 아이템)"] --> S1A["Stage 1A: 인과 설계도<br/>은폐 루프(Cover-Up Loop) IR"]
    S1A --> S1B["Stage 1B: ASP 컴파일러<br/>core, rules, cards, debates"]
    S1B --> Lint["Clingo 검증기 · 린터<br/>E000-E012, W001 (T1-T4)"]
    Lint -->|"T1-T3: 반례 및<br/>생존 탈출 세계"| LPatch["국소 논리 패치<br/>(실패 시 전체 재컴파일)"]
    LPatch --> Lint
    Lint -->|"T4: 미사용 사실 ·<br/>표면 메타데이터"| DCE["결정론적 DCE +<br/>논리 동결 표면 패치"]
    DCE --> Lint
    Lint -->|"오류 0건"| S2["Stage 2: 재판 대사 작성<br/>(논리 · ASP 동결)"]
    S2 --> S3["Stage 3: 수사 장면 작성<br/>(조사 순서 · 포석 노출 검증)"]
    S3 --> Check["최종 관문<br/>린터 + 자동 WON 플레이 검증"]
    Check --> Runtime["인터랙티브 웹 재판<br/>(동일 Clingo judge.py 공유)"]
```

---

## 핵심 기여

1. **추리 게임플레이의 단조 응답집합 축소(Monotonic Answer-Set Contraction) 형식화**
   - 다중 라운드 재판을 Clingo 탈출 세계의 엄격한 단조 축소($U_0 \supset U_1 \supset \dots \supset U_{\text{end}} = \emptyset$)로 정의합니다.
   - `[반박]`과 `[동의]`를 일관성 가드($\text{Consistent}(\Gamma_t \cup e)$)가 적용된 단일 ASP 의미론으로 통합하며, 단일 카드 증명, 2단 콤보(`shift`/`joint`), 후속 질문(`followup`)이 강제되는 증거 없는 위증(`zero_evidence`), 그리고 Negation-as-Failure(NAF) 비단조 기본값 규칙(`src/culprit/story/naf.py`)을 지원합니다.
   - 상세 명세: [docs/formal-semantics.md](docs/formal-semantics.md)

2. **정적·의미 공정성 린터 (`E000`–`E012`, `W001`)**
   - 모든 정답 경로에 대해 솔버 기반 검사를 수행합니다: 전역 일관성(`E000`), 단독 은탄환·최소 불만족 부분집합(MUS) 깊이 하한(`E001`, `E004`), 생존 세계 축소 기여도를 고려한 미사용 사실 탐지(`E002`), 플레이어 가시성 범위 $V_t$와 `common=false` 규칙 선행 포석(`E003`), 라운드별 탈출 세계 엄격 축소(`E005`), 유일 진범 체크메이트(`E006`), 알리바이 단독 소거 금지(`E007`), 무증거 증명 증인(`E008`), UI 버튼 편향 방지(`E009`, `W001`), 모순 문맥·반박/동의 충돌 차단(`E010`), 카드 1장 용의자 일괄 소거 및 알리바이 최종전 금지(`E011`), 정답 경로별 확정 사실의 정당화(`E012`).

3. **2단계 IR 하강 및 계층형 Clingo CEGIS**
   - 고수준 인과 트릭 설계(**Stage 1A**: 위협·은폐 연산자·메타 증거·부재 기대치를 명시하는 은폐 루프 설계도)와 ASP 컴파일(**Stage 1B**)을 분리합니다.
   - 컴파일러 진단을 4계층(`T1` 스키마·일관성 → `T2` 탈출 세계 반례가 포함된 축소·체크메이트 → `T3` 추론 깊이·알리바이 균형 → `T4` 표면·메타데이터)으로 계층화하고, 사전식 `Best-So-Far` 체크포인트로 퇴행을 방지합니다.
   - 상세 명세: [docs/compiler-cegis.md](docs/compiler-cegis.md)

4. **단계 분리형 수리(Phase-Separated Repair)**
   - 후보가 `T4`에 도달하면 Clingo가 검증하는 결정론적 불필요 코드 제거(`prune_t4_deterministic`)로 미사용 `establishes`와 무효 `readings`를 먼저 정리한 뒤, 핵심 논리(`core`, `open`, 규칙·카드 ASP, `debates`)를 바이트 단위로 동결한 표면 패치만 수행합니다. 불변 `card_id`(`c1..cN`)가 표시 제목(`title`)과 분리되어 제목 수정이 증명 참조를 깨지 않습니다.
   - `T1`–`T3` 구간에서는 국소 구조화 패치를 우선 시도하고, 진전이 없으면 전체 재컴파일 또는 설계도 재작성으로 전환합니다.

5. **검증기–런타임 단일 진실 공급원(Single Source of Truth)**
   - 정적 검증(`culprit verify`), 자동 `WON` 엔드투엔드 플레이 검증(`playthrough()`), 인터랙티브 웹 재판 서버(`culprit serve`)가 모두 [`src/culprit/story/judge.py`](src/culprit/story/judge.py)의 동일한 Clingo 판정 함수를 호출합니다.

---

## 요구 사항

- Python `>=3.14`
- [`uv`](https://docs.astral.sh/uv/) (권장) 또는 표준 PEP 517 Python 환경
- 런타임 의존성: `clingo>=5.8`, `pydantic>=2.14` (자동 설치)
- 선택 사항: OpenAI 호환 API 키 (LLM 사건 생성·대사 재작성 시에만 필요하며, 검증·테스트·샘플 플레이는 완전 오프라인으로 동작합니다)

---

## 빠른 시작

### 1. 설치 및 테스트 실행

```bash
uv sync
uv run pytest
```

### 2. 중립 샘플 사건 검증 (오프라인)

```bash
uv run culprit verify content/sample/story.json --pack content/sample
```

### 3. 로컬 웹 뷰어로 샘플 사건 플레이 (오프라인)

```bash
uv run culprit serve content/sample/story.json --pack content/sample --port 8765
```

브라우저에서 `http://127.0.0.1:8765/`를 엽니다.

### 4. LLM으로 검증된 새 추리 사건 생성

`culprit generate`의 기본 어댑터는 표준 OpenAI 호환 HTTP 제공자(`openai-compat`)입니다. 엄격한 JSON Schema `response_format`을 지원하는 OpenAI, Gemini OpenAI 호환 엔드포인트, LiteLLM, vLLM, Ollama 등과 바로 연동할 수 있습니다.

```bash
export OPENAI_API_KEY="your-api-key"

# 네트워크 호출 없이 컴파일 프롬프트와 JSON 스키마만 미리 확인:
uv run culprit generate \
  --pack content/manor \
  --out /tmp/case.json \
  --slo --debates 4 --dry-run

# 전체 합성 실행 (Stage 1A/1B CEGIS -> Stage 2 재판 대사 -> Stage 3 수사 장면 -> 최종 플레이 검증):
uv run culprit generate \
  --pack content/manor \
  --out /tmp/case.json \
  --slo --debates 4 \
  --provider openai-compat \
  --model gpt-4.1-mini
```

`--base-url`(또는 `OPENAI_BASE_URL`)과 `--api-key-env`로 임의의 OpenAI 호환 엔드포인트를 지정할 수 있습니다.

```bash
export GEMINI_API_KEY="your-key"
uv run culprit generate \
  --pack content/manor \
  --out /tmp/case.json \
  --slo --debates 4 \
  --provider openai-compat \
  --base-url https://generativelanguage.googleapis.com/v1beta/openai \
  --api-key-env GEMINI_API_KEY \
  --model gemini-2.5-pro
```

---

## CLI 명령 요약

| 명령 | 설명 |
| --- | --- |
| `culprit verify <case.json> --pack <pack> [--stage logic\|full] [--v2] [--slo] [--strict-warn]` | 스키마, 팩 바인딩, ASP 판정 일치 여부 및 (`--slo` 지정 시) `E000`–`E012` 공정성 불변식을 검증합니다. |
| `culprit generate --pack <pack> --out <out.json> [--debates N] [--theme TEXT] [--slo] [--require-zero-evidence] [--require-agree] [--stop-after logic\|trial\|scenes]` | 전체 사건 합성 파이프라인을 실행하거나 `--from-logic`/`--from-trial`로 중간 단계부터 이어갑니다. 실행 디렉터리에 단계별 토큰·소요 시간 통계(`stats.json`)를 자동 저장합니다. |
| `culprit rewrite-trial <case.json> --pack <pack> --out <out.json> [--only-path ...] [--list-paths] [--note TEXT]` | 논리·ASP·판정을 동결한 채 전체 또는 특정 경로의 재판 대사만 재작성합니다. |
| `culprit rewrite-scenes <case.json> --pack <pack> --out <out.json> [--only ...] [--only-slot ...] [--list-slots] [--note TEXT]` | 카드 공개와 포석 노출 불변식을 유지하면서 전체 또는 특정 슬롯(`slot_id`, `scene:N`, `card:cK`)의 수사 장면만 재작성합니다. |
| `culprit serve [case.json] --pack <pack> [--host 127.0.0.1] [--port 8765] [--state-dir DIR]` | Python/Clingo 엔진 기반 로컬 인터랙티브 웹 재판 서버를 실행합니다. |

### 플러그형 모델 어댑터 (`src/culprit/llm.py`)

모든 생성·재작성 명령은 무상태(stateless)·도구 비활성(tool-free) 구조화 출력 인터페이스를 공유합니다(`--provider`):

| 어댑터 | 전송 방식 | 설정 방법 |
| --- | --- | --- |
| `openai-compat` *(기본값)* | HTTPS `POST /chat/completions` (`response_format: json_schema`, `strict: true`) | `OPENAI_API_KEY` (또는 `--api-key-env`), `OPENAI_BASE_URL` (또는 `--base-url`), `--model` |
| `claude` | 로컬 `claude -p --safe-mode --tools "" --json-schema` CLI | `PATH` 상의 `claude`, `--model` |
| `codex` | 격리된 로컬 `codex exec --ephemeral --output-schema` CLI | `codex` 및 `$CULPRIT_HOME/codex-home` 로그인, `--model` |
| `siwc` | Sign in with ChatGPT 기반 도구 없는 Responses API (`culprit siwc login\|status\|smoke`) | `$CULPRIT_HOME`(기본 `~/.local/state/culprit`) OAuth 자격 증명, `--model` |

---

## 저장소 구조

```text
culprit/
├── benchmarks/        # RQ1–RQ4 벤치마크와 동결된 JSON 결과
├── formal/             # Lean 4.36.0 형식화와 정리 공리 감사
├── paper/              # 기술 보고서 PDF (culprit.pdf)
├── content/
│   ├── sample/          # 6개 방 중립 샘플 팩 + 검증된 플레이 가능 story.json
│   └── manor/           # 다중 라운드 합성을 위한 11개 방 중립 저택 팩
├── docs/
│   ├── formal-semantics.md  # ASP 세계 모델, RFC-002 의미론, E000-E012 명세 (영어)
│   └── compiler-cegis.md    # 1A/1B IR, 계층형 CEGIS, DCE 및 단계 분리 수리 (영어)
├── scripts/
│   └── audit_release.py     # 결정론적 릴리스 위생 및 Git 오브젝트 감사 스크립트
├── src/culprit/
│   ├── story/           # Clingo 판정기(judge.py), 공정성 린터(lint.py),
│   │                    # 사례 스키마(case.py), 게임 상태머신(game.py), 난이도 측정(difficulty.py)
│   ├── compiler/        # 1A/1B 합성(phase4_logic.py, generate_logic.py),
│   │                    # 검증기(check_c2.py), 재판·장면 작성기, 자동 플레이 검증
│   ├── web/             # 브라우저 UI (정적 JS/CSS/HTML; 클라이언트 판정 로직 없음)
│   ├── llm.py           # 무상태 구조화 출력 어댑터 계층
│   ├── siwc.py          # 선택적 OAuth Responses API 어댑터
│   ├── server.py        # 로컬 HTTP 런타임
│   └── cli.py           # 통합 `culprit` CLI 진입점
└── tests/               # 단위·린터·컴파일러·어댑터·서버·웹 스크립트 테스트
```

---

## 검증 산출물

- Lean 4.36.0 형식화는 Lean 소스 1,362줄로 구성되며 정리 21개의 공리 의존성을 검사합니다. [Lean 소스](formal/)
- RQ1–RQ4 벤치마크 실행 방법과 동결된 JSON 결과를 제공합니다. [벤치마크](benchmarks/)
- 기술 보고서 PDF를 이 저장소에서 바로 확인할 수 있습니다. [기술 보고서 (`paper/culprit.pdf`)](paper/culprit.pdf)

## 상세 문서

- [**Formal Semantics & Fairness Invariants (영문)**](docs/formal-semantics.md) — 응답집합 축소 모델, `[반박]`/`[동의]`/`zero_evidence`/콤보/NAF 의미론 및 `E000`–`E012`, `W001`의 엄밀한 형식 정의.
- [**Two-Stage Compiler & Tiered CEGIS Architecture (영문)**](docs/compiler-cegis.md) — 은폐 루프 IR(`1A` → `1B`), 문법/솔버 계층 분리, 4계층 진단(`T1`–`T4`), Clingo 반례 추출, 결정론적 DCE 및 논리 동결 수리.

---

## 라이선스 및 저작권 표시

- 소스 코드 및 문서는 **MIT 라이선스**로 배포됩니다([LICENSE](LICENSE)).
- 핵심 런타임 의존성 역시 허용적 라이선스를 따릅니다: `clingo`(MIT), `pydantic`(MIT).
- 웹 UI에 동봉된 픽셀 글꼴 `Galmuri14.woff2`(`src/culprit/web/fonts/Galmuri14.woff2`)의 저작권은 Lee Minseo에게 있으며 **SIL Open Font License 1.1**([OFL.txt](src/culprit/web/fonts/OFL.txt))에 따라 재배포됩니다.
