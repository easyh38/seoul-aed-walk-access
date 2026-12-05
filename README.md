# 실보행 경로 기반 AED 접근성 분석 시스템

서울시 AED까지 **실제로 걸어서** 4분 안에 닿을 수 있는지를 보행 경로와 운영시간으로 분석해,
AED 사각지대와 가장 빨리 닿는 AED까지의 경로를 지도로 보여 주는 웹서비스입니다.

![화면 캡처: 강남역 근처를 누르면 걸어서 가장 빨리 닿는 AED와 경로, 직선거리 1위와의 차이를 보여 준다](docs/screenshot.png)

> **이 서비스는 119 신고를 대신하지 않는 분석·참고용 도구입니다.** 심정지 의심 상황에서는 먼저 119에 신고하세요.
> 표시되는 AED 위치·운영 상태·도보 시간은 데이터와 계산 방식의 한계로 실제와 다를 수 있습니다.

## 목차
- [배경](#배경) · [이 프로젝트가 다른 점](#이-프로젝트가-다른-점) · [주요 기능](#주요-기능) · [시스템 구조](#시스템-구조) · [분석 방법](#분석-방법) · [분석 결과](#분석-결과)
- [실행 방법](#실행-방법) · [서버 배포](#서버-배포) · [API](#api) · [폴더 구조](#폴더-구조)
- [한계](#한계) · [데이터 출처](#데이터-출처) · [라이선스](#라이선스) · [팀](#팀)

## 배경
AED 접근성을 직선거리로 분석하면 도로 구조, 하천, 큰길, 단지 담장 같은 실제 보행 제약이 빠집니다.
지도에서 가까워 보이는 AED도 실제로 걸으면 한참 돌아가야 할 수 있습니다.
이 프로젝트는 OpenStreetMap 보행 도로망과 Valhalla 경로 엔진으로 서울시 AED까지의 실제 보행 시간을 계산하고,
골든타임(4분) 안에 AED에 닿기 어려운 지역을 직선거리 기준과 비교해 보여 줍니다.

## 이 프로젝트가 다른 점
1. **직선거리가 아니라 실제 보행 경로로 판단합니다.**
   직선거리로는 서울 격자의 약 79%가 4분 안에 AED에 닿는 것처럼 보이지만, 실제 보행 경로로는 약 65%입니다.
2. **AED 위치를 실제 설치 건물로 보정합니다.**
   공공데이터 좌표는 도로명주소를 건물·단지 대표점으로 바꾼 값이라, 같은 단지·캠퍼스의 AED가 한 점에 겹칩니다.
   도로명주소 전자지도와 OSM으로 설치 장소에 적힌 동·건물("105동", "제2별관")을 찾아 옮겨,
   설치 장소가 특정 건물을 가리키는 AED 893대 중 그 건물 안에 위치한 비율을 **28% → 99%**로 높였습니다.
   서로 다른 건물의 AED가 한 점에 겹친 경우도 966대에서 202대로 줄었습니다.
   그래서 "가장 빨리 닿는 AED"와 도보 경로가 단지 대표점이 아니라 실제 설치 건물을 기준으로 계산됩니다.

## 주요 기능
- **가장 빨리 닿는 AED 찾기**: 지도를 누른 지점에서 실제 도보 시간이 가장 짧은 AED, 경로, 다음 후보 2개.
  직선거리 1위와 다르면 "직선으로는 가깝지만 실제로는 N분" 안내
- **도달 구역·사각지대 레이어**: AED별 4분(편도)·2분(왕복 기준) 실보행 도달 구역과 그 바깥 사각지대
- **직선거리 vs 실보행 비교**: 반경 340m(170m) 원과 실보행 도달 구역을 겹쳐 차이를 보여 줌
- **실시간 반영**: 지금(서울 시각) 운영 중인 AED만으로 지도·도달 구역·통계·찾기를 다시 계산 (공휴일 반영, 30분 캐시)
- **자치구별 통계**: 25개 구의 실보행 커버리지 순위, 직선 대비 차이(%p), 사각지대 면적
- **AED 위치 보정**: 같은 건물에 겹친 AED를 대수 마커로 묶어 설치 장소(층·동) 목록으로 보여 주고,
  설치 장소에 적힌 동·건물(101동, 본관 등)로 옮기며, 위치가 의심스러운 AED에는 안내를 표시
- **오류 제보**: AED를 골라 오류 유형과 설명을 제출 (개인정보 저장 없음)

## 시스템 구조

```mermaid
flowchart LR
    subgraph 준비["분석 파이프라인 (노트북, 한 번 실행)"]
        API[(공공데이터 AED API)] --> P1[01 수집] --> P2[02 정제] --> PR[02 위치 보정]
        OSM[(OSM 서울 지도)] --> PR
        PR --> P3[03 DB 적재] --> P4[04 등시선 2·4분] --> P5[05~06 100m 격자 판정] --> P7[07 지표·레이어]
    end
    OSM --> V[Valhalla<br/>보행 경로 엔진]
    P4 -- /isochrone --> V
    P3 & P4 & P5 & P7 --> DB[(PostgreSQL<br/>+ PostGIS)]

    subgraph 서비스["서비스 (Docker Compose)"]
        N[Nginx :80<br/>화면 파일 + /api 전달] --> F[FastAPI]
        F --> DB
        F -- 도보 시간·경로 --> V
    end
    U([브라우저<br/>Leaflet 지도]) --> N
```

| 구성 요소 | 기술 | 역할 |
| --- | --- | --- |
| 지도 데이터 | OpenStreetMap | 서울시 보행 도로망 |
| 경로 엔진 | Valhalla 3.9.2 | 등시선(도달 구역), 다대다 도보 시간, 경로 |
| 공간 DB | PostgreSQL 16 + PostGIS 3.4 | AED, 등시선, 격자 판정, 지표, 제보 저장 |
| 분석 | Python 3.12 (GeoPandas, Shapely, SQLAlchemy) | 수집·정제·위치 보정·지표 계산 |
| 백엔드 | FastAPI + Uvicorn | 지도 데이터, 찾기, 통계, 실시간 반영, 제보 API |
| 화면 | HTML/CSS/JavaScript + Leaflet 1.9.4 | 한 페이지 지도 (빌드 도구 없음) |
| 웹 서버 | Nginx 1.31 | 화면 파일 제공, `/api` 전달, gzip, 개인정보 없는 접속 기록 |
| 실행 환경 | Docker Compose | DB·Valhalla·API·Nginx 통합 실행 |

## 분석 방법
`config.yaml`에 분석 조건을 모았습니다. 보행 속도 **5.1km/h**, 격자 **100m**,
편도 **4분**(직선 기준 반경 340m), 왕복 기준 **편도 2분**(170m).

| 단계 | 스크립트 | 하는 일 |
| --- | --- | --- |
| 수집 | `01_collect.py` | 공공데이터 AED API 전체 페이지를 받아 원본 그대로 저장 |
| 정제 | `02_clean.py` | 좌표·주소·중복 검사, 운영시간 해석(`2400`, 자정 넘김, 빈 값) → `results/cleaning_report.csv` |
| 위치 보정 | `02_refine_location.py` | AED를 설치 장소에 적힌 동·건물(도로명주소 전자지도, 없으면 OSM)로 재배치, 위치 의심 표시 → `results/location_review.csv` |
| 적재 | `03_load_district.py`, `03_load_aed.py` | 자치구 경계 25개, AED를 PostGIS에 적재 |
| 등시선 | `04_isochrone.py`, `04_load_isochrones.py` | AED마다 Valhalla 2·4분 도보 도달 구역 계산·적재 (중단 후 이어서 계산, 좌표가 바뀐 AED만 다시 계산) |
| 격자 판정 | `05_generate_grid.py`, `06_analyze_accessibility.py` | 서울 100m 격자 점마다 직선거리·실보행 도달 여부 판정 |
| 지표 | `07_build_metrics.py`, `plot_metrics.py` | 서울·자치구별 커버리지, 차이(%p), 사각지대 면적, 화면용 합친 다각형, 그래프 |

`python pipeline/run_all.py`가 위 단계를 순서대로 실행하고 하나라도 실패하면 멈춥니다
(`--list`로 단계 확인, `--from`/`--to`로 일부만 실행). 같은 입력이면 몇 번 돌려도 같은 결과가 나옵니다.

## 분석 결과
2026-11-25 수집 AED 11,745대 + 수동 추가 4대(숭실대, [data/manual/](data/manual/README.md)), 2026-11-16 OSM 지도 기준 (`results/metrics.csv`, run 7).
위치 보정에 도로명주소 전자지도를 쓴 결과입니다. 전자지도 없이 실행하면(OSM 보정만) 편도 4분 실보행 커버리지는 64.80%로 약간 낮게 나옵니다.

| 기준 | 직선거리 커버리지 | 실보행 커버리지 | 차이 | 실보행 사각지대 |
| --- | ---: | ---: | ---: | ---: |
| 편도 4분 (340m) | 78.68% | **65.04%** | 13.64%p | 211.84km² |
| 왕복 기준 편도 2분 (170m) | 55.09% | **43.56%** | 11.53%p | 342.23km² |

직선거리로 판정하면 서울 격자의 약 79%가 4분 안에 AED에 닿는 것처럼 보이지만,
실제 보행 경로로는 약 65%에 그칩니다. 차이는 자치구마다 크게 달라 동대문구 5.2%p에서 용산구 22.8%p까지 벌어집니다 (편도 기준).

| 자치구별 실보행 커버리지 | 직선 vs 실보행 | 편도 vs 왕복 기준 |
| --- | --- | --- |
| ![자치구별 실보행 커버리지](results/graphs/01_district_walk_coverage.png) | ![직선 vs 실보행](results/graphs/02_district_straight_vs_walk.png) | ![편도 vs 왕복](results/graphs/03_oneway_vs_roundtrip.png) |

**평일 낮 vs 밤** (운영시간 반영, 편도 4분, 2026-12-02 수요일)

| 시각 | 운영 중 AED | 실보행 커버리지 | 실보행 사각지대 |
| --- | ---: | ---: | ---: |
| 평상시 (전체 AED) | 11,749 | 65.04% | 211.84km² |
| 평일 14:00 | 11,714 | 65.02% | 211.97km² |
| 평일 22:00 | 6,516 | **54.65%** | **274.27km²** |

밤 10시에는 운영 중인 AED가 절반 가까이(45%) 줄어, 4분 안에 AED에 닿는 곳이 약 10%p 줄고 사각지대가 약 62km² 넓어집니다.
낮에 운영하는 기관·학교·사무실 AED가 많기 때문이며, 감소 폭은 중랑구(75.9% → 57.4%), 금천구(79.2% → 64.7%), 서대문구(81.8% → 67.5%) 순으로 큽니다.
운영시간 정보가 없는 AED는 운영 중으로 간주했으므로 실제 밤 커버리지는 이보다 낮을 수 있습니다.
([results/availability_metrics_20261202_140000.csv](results/availability_metrics_20261202_140000.csv), [22:00](results/availability_metrics_20261202_220000.csv))

| 평일 14:00 | 평일 22:00 |
| --- | --- |
| ![평일 낮 14시 실시간 반영 지도](docs/day_night/day_layers.png) | ![평일 밤 22시 실시간 반영 지도](docs/day_night/night_layers.png) |
| ![평일 낮 14시 통계](docs/day_night/day_stats.png) | ![평일 밤 22시 통계](docs/day_night/night_stats.png) |

다시 계산하려면 (DB는 바꾸지 않고 CSV만 만듦):
```bash
python -m pipeline.analyze_availability --datetime 2026-12-02T22:00
python pipeline/08_analyze_available_accessibility.py --at 2026-12-02T22:00 --apply
```
화면의 "실시간 반영"은 API 서버의 현재 시각을 씁니다. 캡처용으로 시각을 고정하려면
`AED_FIXED_NOW=2026-12-02T22:00 docker compose up -d api`로 다시 띄우고, 끝나면 `docker compose up -d api`로 되돌립니다 (서버 배포 때는 쓰지 않음).

**검증**
- 자동 판정 정확성: QGIS에서 격자 20개를 직접 확인, 2분·4분 판정 40건 모두 일치 ([docs/manual_validation.md](docs/manual_validation.md))
- 데이터 품질: 원본 11,745건 중 제외 0건, 운영시간 일부 빈값 AED는 "정보 없음"(운영 중으로 간주)으로 처리 ([results/cleaning_report.csv](results/cleaning_report.csv))
- 등시선 계산 실패: 0건
- 위치 보정: 931건 재배치 (아파트 동 605건, 설치 장소에 적힌 건물 이름 316건, 주소가 다른 AED와 겹친 10건), 직접 확인해 고친 1건([data/manual/location_fixes.csv](data/manual/location_fixes.csv)).
  설치 장소가 특정 건물을 가리키는 AED 893대 중 좌표가 그 건물 안에 있던 것은 250대(28%)였으나 보정 후 888대(99%).
  서로 다른 건물의 AED가 한 점에 겹친 경우 966대 → 202대
- 위치 의심 236건 (자치구 불일치 20건, 같은 점에 다른 주소 71건, 주소 건물에서 300m 넘게 떨어짐 186건) ([results/location_review.csv](results/location_review.csv))
- `/api/nearest` 응답 시간: 서울 10개 지점 평균 0.27초, 최대 1.73초 (서버 시작 후 첫 요청, 이후 0.07~0.23초)
- 자동 테스트: `pytest` 226개 통과

## 실행 방법

### 요구사항
- Ubuntu 24.04 (WSL2 포함), Docker + Docker Compose, Python 3.12, osmium-tool
- 메모리 8GB 이상 권장 (Valhalla 지도 가공, 등시선 1.1만 개 계산)
- [공공데이터포털](https://www.data.go.kr) "국립중앙의료원_전국 자동심장충격기(AED) 정보 조회 서비스" 인증키 (Decoding 키)

### 1. 저장소와 환경변수
```bash
git clone https://github.com/easyh38/seoul-aed-walk-access.git
cd seoul-aed-walk-access
cp .env.example .env    # POSTGRES_PASSWORD, DATABASE_URL의 비밀번호, AED_API_KEY 입력
```

### 2. 서울 지도 준비
```bash
wget https://download.geofabrik.de/asia/south-korea-latest.osm.pbf
osmium extract -b 126.76,37.41,127.19,37.72 south-korea-latest.osm.pbf \
  -o valhalla/custom_files/seoul.osm.pbf
```
`valhalla/custom_files/`에는 서울 파일 하나만 둡니다. Valhalla는 처음 켤 때 이 파일로 타일을 가공하고(수 분),
이후에는 만들어 둔 타일(`valhalla_tiles.tar`)을 씁니다. 위치 보정 단계도 같은 파일을 읽습니다.

**도로명주소 전자지도 (선택, 위치 보정 정확도 향상)**
[주소기반산업지원서비스](https://business.juso.go.kr)에서 "도로명주소 전자지도" 서울특별시 SHP를 신청해 받은 뒤,
zip 안의 아래 파일을 `data/raw/juso/`에 풉니다 (`.shp`·`.shx`·`.dbf` 세 개씩).
```
data/raw/juso/TL_SPBD_BULD.*    # 건물 (상세건물명: 101동 등)
data/raw/juso/TL_SPRD_MANAGE.*  # 도로명
data/raw/juso/TL_SCCO_SIG.*     # 시군구
```
있으면 같은 주소의 건물 중 설치 장소에 적힌 동·건물("101동", "본관", "관리사무소")로 AED를 옮기고,
주소가 다른 AED가 한 점에 겹친 경우 각자 주소의 건물로 나눕니다.
전자지도에 건물 이름이 없는 캠퍼스(예: 숭실대)는 그 주소 건물 범위 안의 OSM 건물 이름으로 맞춥니다. 없으면 아파트 동만 OSM으로 옮깁니다 (파이프라인은 그대로 실행됨).
용량이 크고 각자 신청해 받는 자료라 저장소에는 넣지 않습니다.

### 3. DB와 Valhalla 켜기
```bash
docker volume create aed-db-data          # 처음 한 번 (개발용 DB 볼륨)
docker compose up -d db valhalla
docker compose logs -f valhalla           # 타일 가공이 끝날 때까지 확인 (Ctrl+C로 나오기)
```
따로 띄워 둔 `aed-db`, `valhalla` 컨테이너가 있으면 먼저 `docker stop aed-db valhalla`로 멈춥니다 (포트·볼륨 충돌).

**이미 쓰던 DB 볼륨이면** 파이프라인 전에 칼럼 추가 SQL을 한 번 실행합니다 (새로 만든 DB는 필요 없음, 여러 번 실행해도 안전).
빠뜨리면 AED 적재 단계와 `/api/aeds`가 `column "location_source" does not exist`로 실패합니다.
```bash
for f in db/migrations/*.sql; do
  docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' < "$f"
done
```

### 4. 분석 파이프라인 실행 (호스트)
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r pipeline/requirements.txt -r api/requirements.txt -r requirements-dev.txt
python pipeline/run_all.py                # 수집부터 지표까지 전체 (등시선 계산이 가장 오래 걸림, 8GB 노트북 기준 약 22분)
```
이미 받은 원본으로 다시 계산하려면 `--from clean`, 위치 보정부터는 `--from refine`.

### 5. 서비스 전체 실행 (개발용, 이 컴퓨터에서만 접속)
```bash
docker compose up -d --build
docker compose ps                         # 모두 running / db는 healthy
```
브라우저에서 **http://localhost:8080** 을 엽니다. API 문서는 http://localhost:8080/docs.

접속은 Docker를 띄운 컴퓨터에서만 됩니다(WSL2는 Windows 브라우저도 가능). VM이나 다른 컴퓨터에서 접속하려면 [서버 배포](#서버-배포) 설정을 쓰세요.

WSL이나 Docker Desktop을 다시 시작한 뒤 db 컨테이너가 꺼져 있으면(`docker compose ps`에 `Exited`, 로그에 `init.sql ... not a directory`)
`docker compose up -d db`로 컨테이너만 다시 만듭니다. 데이터는 볼륨에 있어 그대로 남습니다.

### 테스트
```bash
pytest
```

### 배경지도
기본은 **OpenStreetMap 타일**이며, 그대로 쓰는 것을 권장합니다 (`.env`의 `VWORLD_KEY`는 비워 둠).
도보 경로와 도달 구역을 OSM 보행로로 계산하므로, 배경도 OSM이어야 경로선이 지도의 골목·단지 통로·계단과 맞습니다.
VWorld 기본 지도는 큰길 위주라 이런 길과 건물 이름이 많이 빠져 있고, 앱의 회색조 처리로 더 흐리게 보입니다.
`tile.openstreetmap.org`는 [이용 정책](https://operations.osmfoundation.org/policies/tiles/)상 트래픽이 많은 서비스용이 아니므로,
실제 서비스로 운영할 때는 타일 제공 업체나 자체 타일 서버로 바꿉니다.

VWorld를 쓰려면(선택) `.env`의 `VWORLD_KEY`에 [VWorld](https://www.vworld.kr) 인증키(서비스 URL 등록 필요)를 넣습니다.
키는 Docker의 Nginx가 시작할 때 `index.html`에 끼워 넣습니다(`nginx/templates/vworld.conf.template`).
그래서 저장소에는 남지 않고, Nginx를 거치지 않는 uvicorn 단독 실행(:8000)에서는 OSM 지도로 보입니다.
키를 바꾼 뒤에는 `docker compose up -d nginx`로 Nginx를 다시 만듭니다.

## 서버 배포
무거운 계산(지도 가공, 등시선)은 노트북에서 끝내고, 서버에는 **가공된 Valhalla 폴더와 DB 덤프만** 옮깁니다.
서버용 설정(`docker-compose.prod.yml`)은 Nginx 80번만 열고 DB·Valhalla·API 포트는 닫습니다.

```bash
# [노트북] Valhalla 폴더와 DB 덤프 보내기
scp -r valhalla/custom_files 사용자@서버IP:~/seoul-aed-walk-access/valhalla/
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > aed.dump
scp aed.dump 사용자@서버IP:~/seoul-aed-walk-access/

# [서버] 코드 받기, .env 작성(비밀번호는 노트북과 다르게) 후
export COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
docker compose up -d db
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < aed.dump
docker compose up -d --build
```
방화벽은 SSH(22)와 HTTP(80)만 엽니다. 같은 네트워크에서는 브라우저로 `http://서버IP`에 접속합니다.
서버에 SSH로 접속할 때마다 `COMPOSE_FILE`이 필요하므로 `~/.bashrc`에 위 `export` 줄을 넣어 둡니다
(빠뜨리면 개발용 설정으로 떠서 Nginx가 `127.0.0.1:8080`에만 열립니다).
모든 서비스에 `restart: unless-stopped`가 있어 서버를 재부팅해도 컨테이너가 자동으로 다시 켜집니다.

### 외부 접속 (Cloudflare Quick Tunnel)
배포 서버는 VMware 위의 Ubuntu VM이라 내부망 IP만 있고 공인 IP가 없습니다.
그래서 서버에서 Cloudflare로 나가는 터널을 열어, 외부에서는 `https://<랜덤>.trycloudflare.com` 주소로 Nginx(80)에 접속합니다.
가입·도메인·공유기 설정이 필요 없고 HTTPS가 붙으므로 **"내 위치" 버튼도 서버에서 동작**합니다
(브라우저는 HTTPS나 localhost에서만 위치를 줌). API는 `/api/...` 상대경로로 호출하므로 코드 수정은 없습니다.

```bash
# [서버] cloudflared 설치 (처음 한 번)
curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -o cloudflared.deb
sudo dpkg -i cloudflared.deb

# SSH가 끊겨도 유지되도록 tmux 안에서 실행 → 로그의 trycloudflare 주소를 복사 → Ctrl+b, d로 빠져나오기
tmux new -s tunnel
cloudflared tunnel --url http://localhost:80

tmux attach -t tunnel                     # 나중에 주소·로그 다시 보기
```
- 터널은 **Nginx 80번 하나만** 외부에 연결합니다. DB·Valhalla·API는 터널로도 닿지 않습니다.
- cloudflared를 다시 실행하면(서버 재부팅 포함) **주소가 바뀝니다.** 재부팅하면 컨테이너는 자동으로 켜지지만 터널은 다시 실행해야 합니다.
- Quick Tunnel은 Cloudflare가 테스트용으로 제공하는 무료 기능이라 가용성 보장이 없습니다. 이 프로젝트는 시연 기간에만 사용하며,
  상시 운영한다면 도메인을 연결한 Named Tunnel이나 공인 IP가 있는 클라우드 서버(Nginx + Let's Encrypt)로 옮깁니다.

### 배포 확인
배포 환경: VMware Workstation VM (메모리 4GB, CPU 2개, 디스크 30GB, 네트워크 Bridged), Ubuntu 26.04.1 LTS, Docker 29.10.1, Docker Compose v5.8.1

| 확인 항목 | 방법 | 결과 |
| --- | --- | --- |
| 서버 환경 | VMware VM 설정, `lsb_release -a`, `docker --version && docker compose version` | ![캡처](docs/deploy/00_server_environment.png) |
| 서버에서 서비스 실행 | `docker compose ps`: 4개 모두 Up, 외부 공개 포트는 Nginx `0.0.0.0:80`뿐 | ![캡처](docs/deploy/01_compose_ps.png) |
| 내부 포트 차단 | 같은 네트워크의 호스트 PC에서 `Test-NetConnection`: 80 열림, 5432·8000·8002 닫힘 | ![캡처](docs/deploy/02_ports_check.png) |
| 터널 실행 | `cloudflared tunnel --url http://localhost:80` 로그의 trycloudflare 주소 | ![캡처](docs/deploy/03_tunnel.png) |
| 외부 접속 (PC) | 터널 주소(HTTPS)로 접속 → 지도 클릭 → 가장 빨리 닿는 AED와 경로 표시 | ![캡처](docs/deploy/05_desktop_map.png) |
| 외부 접속 (휴대폰) | 위치 지정 앱으로 숭실대 좌표를 준 뒤 "내 위치" → 그 위치에서 AED 찾기 (HTTPS라서 위치 허용됨) | ![캡처](docs/deploy/04_mobile_map.png) |

캡처 속 터널 주소는 촬영 시점의 임시 주소라 지금은 접속되지 않습니다.

## API
FastAPI가 `/docs`에 문서를 자동 생성합니다.

| 메서드 | 경로 | 기능 | 주요 파라미터 |
| --- | --- | --- | --- |
| GET | `/api/aeds` | 화면 범위 안 AED (GeoJSON) | `west`, `south`, `east`, `north`, `open_now` |
| GET | `/api/layers/coverage` | 실보행 도달 구역 다각형 | `mode`(oneway/roundtrip), `open_now` |
| GET | `/api/layers/deadzone` | 사각지대 다각형 | `mode`, `open_now` |
| GET | `/api/stats` | 서울·자치구 지표와 순위 | `mode`, `open_now` |
| GET | `/api/nearest` | 가장 빨리 닿는 AED, 경로, 후보 | `lat`, `lon`, `open_now`, `aed_id` |
| POST | `/api/reports` | 오류 제보 | `aed_id`, `type`, `description` |
| GET | `/api/meta` | 데이터 기준일, 분석 설정 | - |

AED 정보에는 좌표 출처(`location_source`: `api` / `juso_building` / `juso_address` / `osm_building`)와
위치 의심 표시(`location_flags`: `gu_mismatch`, `mixed_address`, `address_far`)가 들어갑니다.

## 폴더 구조
```
seoul-aed-walk-access/
├── api/                  # FastAPI (routers/: aeds, layers, stats, nearest, reports, meta)
├── pipeline/             # 분석 파이프라인 01~07, run_all.py
├── db/                   # init.sql(스키마), migrations/(기존 DB용 칼럼 추가)
├── web/                  # 화면 (index.html, css/, js/, data/, vendor/leaflet)
├── nginx/                # Nginx 설정
├── valhalla/custom_files # 서울 OSM 지도와 가공 타일 (Git 제외)
├── data/                 # raw/(AED 원본, 자치구 경계), clean/(정제 CSV, Git 제외)
├── results/              # 지표 CSV, 그래프, 정제·위치 검토 목록, 수동 검증 자료
├── tests/                # pytest
├── docs/                 # 협업 규칙, 수동 검증 기록, 낮·밤 비교(day_night/)와 배포 확인(deploy/) 캡처
├── config.yaml           # 분석 조건
├── docker-compose.yml    # 개발용 (포트는 127.0.0.1에만)
└── docker-compose.prod.yml  # 서버용 덮어쓰기 (80번만 공개)
```

## 한계
- **AED 위치**: 공공데이터 좌표는 도로명주소를 건물(단지) 대표점으로 바꾼 값이라, 같은 건물의 AED가 한 점에 겹칩니다.
  설치 장소에 동·건물 이름이 적힌 AED(931대)는 그 건물로 옮겼지만, 층별 AED는 지도에서 나눌 수 없습니다.
  좌표가 주소 건물에서 멀리 떨어진 AED(186대)는 좌표와 주소 중 어느 쪽이 틀렸는지 알 수 없어 옮기지 않았습니다.
- **수동 추가 AED**: 공공데이터에 없는 AED 4대(숭실대)를 기관 안내 자료로 추가했습니다. 다른 지역은 같은 확인을 하지 않았으므로,
  공공데이터 누락은 서울 전체에 있을 수 있습니다.
- **OSM 보행로 완성도**: 횡단보도, 육교, 지하보도, 단지 안 통로가 OSM에 없거나 막혀 있으면 실제보다 돌아가는 경로가 나올 수 있습니다.
- **건물 내부 이동 미반영**: 건물 입구까지만 계산합니다. 고층·지하의 AED는 실제로 더 오래 걸립니다.
- **찾기 결과와 사각지대 경계**: 찾기는 누른 곳→보행로, 보행로→AED의 도로 밖 구간을 직선거리로 더해 시간을 계산하지만,
  도달 구역·사각지대는 AED가 붙은 보행로에서 시작해 도로망 결과를 다각형으로 근사한 값입니다.
  그래서 경계 근처나 큰 블록 안쪽에서는 지도 색과 찾기 결과(4분 안/넘음)가 다를 수 있습니다.
- **운영시간**: 원본의 운영시간이 비어 있거나 실제와 다를 수 있습니다. 빈 값은 운영 중으로 간주합니다.
- **데이터 시점**: AED와 OSM 데이터는 계속 바뀝니다. 갱신은 파이프라인을 수동으로 다시 실행합니다.
- **119를 대신하지 않습니다.**

## 데이터 출처
- 지도·보행 도로망: © OpenStreetMap contributors (ODbL 1.0), Geofabrik 남한 추출본, 기준 2026-11-16
- AED: 국립중앙의료원 「전국 자동심장충격기(AED) 정보 조회 서비스」 (공공데이터포털), 수집 2026-11-25
- 자치구 경계: 통계청 SGIS 시군구 경계 (2025년 2분기)
- 건물(선택, 위치 보정): 행정안전부 도로명주소 전자지도 (주소기반산업지원서비스)
- 수동 추가 AED: 숭실대학교 AED 설치 현황 (2026-12-01 확인, 4대)
- 배경지도: © OpenStreetMap contributors (기본), VWorld (국토교통부, 선택)

## 라이선스
이 저장소는 [MIT 라이선스](LICENSE)를 따릅니다. 사용한 오픈소스와 데이터의 라이선스는 아래와 같습니다.

| 대상 | 라이선스 | 용도 |
| --- | --- | --- |
| OpenStreetMap 데이터 | ODbL 1.0 | 보행 도로망, 위치 보정, 배경지도 |
| Valhalla | MIT | 보행 경로·등시선 |
| PostgreSQL / PostGIS | PostgreSQL License / GPL-2.0 | 공간 DB (수정 없이 사용) |
| osmium-tool | GPL-3.0 | 서울 지도 자르기 (수정 없이 사용) |
| FastAPI / Uvicorn | MIT / BSD-3 | 백엔드 |
| SQLAlchemy / psycopg2 | MIT / LGPL-3.0 | DB 연결 |
| GeoPandas / Shapely / pyogrio | BSD-3 / BSD-3 / MIT | 공간 데이터 처리 |
| requests / PyYAML / python-dotenv | Apache-2.0 / MIT / BSD-3 | API 호출, 설정 |
| holidays | MIT | 한국 공휴일 판단 |
| matplotlib | PSF 계열 | 지표 그래프 |
| pytest | MIT | 테스트 |
| Leaflet | BSD-2 | 지도 화면 |
| Nginx | BSD-2 | 웹 서버 |
| Pretendard / Inter Tight | SIL OFL 1.1 | 글꼴 (CDN) |
| AED 공공데이터 | 공공데이터포털 이용 조건 | 출처·기준일 표시 |
| VWorld 배경지도 | 공간정보 오픈플랫폼 이용약관 | 배경지도 (선택) |

## 팀
| GitHub | 역할 |
| --- | --- |
| [@daechi0910](https://github.com/daechi0910) | 데이터 수집·분석: AED 수집 파이프라인, 자치구 경계, 운영시간·공휴일 판정, 시각별 접근성 분석, 분석 그래프, QGIS 수동 검증, Docker Compose·Nginx 초기 구성 |
| [@easyh38](https://github.com/easyh38) | 파이프라인 정비·서비스: 재실행 가능한 파이프라인(run_all), 왕복 지표, AED 위치 보정, DB 스키마·마이그레이션, FastAPI, 웹 화면, 배포 보안, 문서 |

설계 문서(요구사항 PRD + 단계별 개발 가이드)는 [guideline.md](guideline.md),
협업 규칙(Issue → 브랜치 → PR → 리뷰 → 병합)은 [docs/WORKFLOW.md](docs/WORKFLOW.md)를 따릅니다.
