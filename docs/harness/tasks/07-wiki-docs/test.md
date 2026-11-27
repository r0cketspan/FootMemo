# 07-wiki-docs — 테스트 설계

프레임워크: pytest. 입력 = 06 fixture(`tests/fixtures/raw_mini`)로 `build_canonical(years=(2018,2022))`한 격리 루트 Canonical(모듈 scope fixture `canonical_conn`). 네트워크·GPU 0.
렌더 함수 단위 케이스는 DB 없이 손으로 만든 dict 입력으로 검증한다.

## ① 단위테스트 (tests/test_wiki.py)

### render (순수 함수)
| # | 케이스 | 입력 | 기대 |
|---|---|---|---|
| R1 | slug | `"Kylian Mbappé"`, `"Mario Mandžukić"`, `"Côte d'Ivoire"`, `"!!!"` | `kylian_mbappe`, `mario_mandzukic`, `cote_d_ivoire`, `x` |
| R2 | 파일명 | player `{player_id:"P-A1", full_name:"Lionel Messi"}` / match `{match_id:"M-2022-64", home_team_name:"Argentina", away_team_name:"France"}` / team `{year:2022, team_name:"Argentina", team_id:"T-03"}` | `players/lionel_messi_p-a1.md` / `matches/m-2022-64_argentina_vs_france.md` / `teams/2022_argentina_t-03.md` |
| R3 | front matter 왕복 | `render_front_matter({document_id:"player:P-A1", entity_type:"player", title:"Lionel Messi", source_table:"players", source_record_ids:["players:P-A1"], dataset_version:"v"})` + `"\n# x\n"` → `parse_document` | meta 동일, body `# x` 포함, 키 순서 == spec 3.1 |
| R4 | front matter 없음 | `parse_document("# x")` | ValueError |
| R5 | 영문 고유명사 유지 | `render_player`(Messi, 소속 Argentina) | 본문에 `Lionel Messi`, `Argentina` 포함, `메시`·`아르헨티나` 미포함 |
| R6 | 라벨 매핑 | `render_match`(stage `"final"`) | `결승` 포함 |
| R7 | 미매핑 라벨 | stage `"second group stage"` | 원문 그대로 포함, caplog warning |
| R8 | 결정성 | 같은 입력 두 번 렌더 | 문자열 동일 |
| R9 | 빈 값 생략 | match `stadium_name=None` | `경기장` 줄 없음 |

### build (fixture Canonical)
| # | 케이스 | 기대 |
|---|---|---|
| B1 | 유형별 수 | counts: tournament 2, team 6(2018 2 + 2022 4), player 13, match 3, manager 4, award 2 |
| B2 | 메타 4필드 | 모든 `.md`에 대해 `parse_document` → `document_id`, `source_table`, `source_record_ids`(비어 있지 않은 list), `dataset_version == "fjelstul-35a8667-etl1-y2018_2022"` |
| B3 | document_id 규약 | `tournaments/2022.md` → `tournament:WC-2022`; 2022 Argentina 팀 문서 → `team:WC-2022:T-03`; 모두 06 `document_id()` 결과와 동일, 전체 유일 |
| B4 | index.json | 항목 수 == `.md` 파일 수(30), document_id 정렬, 각 `path`의 파일 존재 |
| B5 | 결정적 출력 | 두 번 빌드 → 모든 `.md`와 `index.json` 바이트 동일(`run_meta.json` 제외) |
| B6 | 승부차기 경기 문서 | M-2022-64 문서: `3`·`3` 스코어, `승부차기`, `4`–`2`, 승자 `Argentina`, 키커 4명 이름, `Kingsley Coman` 줄에 실패 표기 |
| B7 | 자책골 표기 | M-2018-64 문서에 `자책골` + `Mario Mandžukić`; P-C1(Mandžukić) 선수 문서 득점 수 0, 자책골 1 줄 |
| B8 | 등록만 | Juan Pérez(P-A3) 문서에 `출전 기록 없음(선수단 등록)` |
| B9 | 동명이인 | `players/juan_perez_p-a3.md`, `players/juan_perez_p-j3.md` 둘 다 존재 |
| B10 | 성적 라벨 | 2022 Japan 팀 문서 `16강`, 2022 Croatia `3위`, 2018 France `우승` |
| B11 | source_record_ids | M-2022-64 문서에 `matches:M-2022-64`, `goals:G-4`, `shootout_kicks:PK-3` 포함, 정렬·중복 없음 |
| B12 | 교체·보관 | 1차 빌드 → 2차 빌드 | `data/documents.prev/` 존재(1차 내용), `data/documents/` 2차 내용, tmp 없음 |
| B13 | 실패 시 보존 | 1차 빌드 → `render_match`를 monkeypatch로 예외 → 2차 빌드 | 예외 전파, `data/documents/` 1차와 동일, tmp 없음 |
| B14 | tmp 잔해 | `.documents.tmp-<pid>` 미리 생성 | 오류(경로 포함), 기존 문서 불변 |
| B15 | SQL 미사용 | `src/footmemo/wiki/*.py` 텍스트에 `SELECT`·`sqlite3.connect` 없음 | 참(조회는 06 queries만) |
| B16 | CLI | Canonical 없는 격리 루트에서 `main(["build-docs"])` | 1, stderr `build-canonical` |

## ② HITL (사용자 직접 실행, 06 이후)

### H1. 생성
```bash
.venv/bin/footmemo build-docs
for d in tournaments teams players matches managers awards; do printf "%s " $d; ls data/documents/$d | wc -l; done
```
- 기대: 6개 모두 ≥1. 참고(06 실측 기반 예상): tournaments 6, matches 384, players 약 3,445, managers 145.

### H2. 메타 4필드 전수 검사
```bash
.venv/bin/python - <<'PY'
from pathlib import Path
from footmemo.wiki.render import parse_document
bad = 0; n = 0
for p in Path("data/documents").rglob("*.md"):
    n += 1; m, _ = parse_document(p.read_text(encoding="utf-8"))
    bad += not all(k in m and m[k] for k in ("document_id","source_table","source_record_ids","dataset_version"))
print("docs", n, "missing_meta", bad)
PY
```
- 기대: `missing_meta 0`.

### H3. 내용 확인(사용자 눈으로)
```bash
cat data/documents/tournaments/2022.md
cat data/documents/matches/m-2022-64_*.md
ls data/documents/players | grep lionel_messi && cat data/documents/players/lionel_messi_*.md
```
- 확인 포인트: 본문 한국어, 고유명사 영문(`Argentina`, `France`, `Lionel Messi`), 결승 `3`-`3` 연장·승부차기 `4`-`2`, 득점·수상 정보가 원본과 일치. 번역된 고유명사(예: `아르헨티나`)가 없어야 한다.
