"""AED 좌표를 보정하고, 위치가 의심스러운 AED에 표시를 단다.

    python pipeline/02_refine_location.py           # 미리보기 (파일 변경 없음)
    python pipeline/02_refine_location.py --apply   # data/clean/aed.csv 갱신 + 검토 목록 저장

API 좌표는 도로명주소를 건물(단지) 대표점 하나로 바꾼 값이라
같은 단지·건물의 AED가 한 점에 겹친다. 이 단계는 두 가지를 한다.

1. 동 단위 재배치: 설치 장소가 "101동 앞"처럼 동 번호를 가진 아파트 AED를 그 동 건물로 옮긴다.
   a. 도로명주소 전자지도(data/raw/juso/, 선택): 주소(도로명·건물번호)가 같은 건물 중
      상세건물명이 "101동"인 건물이 딱 하나면 그 건물로 옮긴다 (location_source=juso_building).
      파일이 없으면 건너뛰고 b만 쓴다.
   b. OSM: a에서 옮기지 못한 AED를, 원래 점이 속한 OSM 단지 경계(landuse=residential 등) 안의
      같은 이름("101동") OSM 건물로 옮긴다. 단지 안에 그 동이 딱 하나일 때만 옮긴다.
   c. 전자지도가 있으면 두 가지를 더 옮긴다.
      - 한 주소에 건물이 여럿인 캠퍼스·관공서: 설치 장소에 적힌 상세건물명("본관", "제2별관")의
        건물이 하나면 그 건물로 (location_source=juso_building)
      - 전자지도에 건물 이름이 없는 캠퍼스: 그 주소의 전자지도 건물 범위 안의 OSM 건물 이름
        (location_source=osm_building)
      - 주소가 다른 AED가 한 점에 겹친 경우: 그 점이 자기 주소의 건물이 아닌 AED를
        자기 주소의 건물로 (location_source=juso_address)
   모든 재배치는 원래 점에서 600m 이내만 한다.
   d. 사람이 확인한 위치 수정 목록(data/manual/location_fixes.csv)이 있으면 그 좌표로 옮긴다
      (location_source=manual_fix). 자동 보정보다 우선한다.
2. 위치 의심 표시 (location_flags):
   - gu_mismatch: 주소의 자치구와 좌표가 놓인 자치구가 다르다 (경계 근처는 제외)
   - mixed_address: 같은 점에 도로명·번지가 다른 AED가 함께 찍혀 있다
   - address_far: 좌표가 자기 주소의 건물(전자지도)에서 300m 넘게 떨어져 있다.
     좌표와 주소 중 무엇이 틀렸는지 알 수 없어 옮기지 않고 표시만 한다

원본 API 좌표는 api_wgs84Lat/api_wgs84Lon에 남긴다.
다시 실행하면 원본 좌표에서 다시 계산하므로 몇 번을 돌려도 결과가 같다.
02_clean을 다시 실행하면 이 칼럼들이 사라지므로 이 단계도 다시 실행한다.
"""

from __future__ import annotations

import argparse
import csv
import math
import re
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import pyogrio
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from shapely.strtree import STRtree


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = PROJECT_ROOT / "data/clean/aed.csv"
PBF_PATH = PROJECT_ROOT / "valhalla/custom_files/seoul.osm.pbf"
SHAPE_PATH = (
    PROJECT_ROOT
    / "data/raw/boundaries/original/bnd_sigungu_11_2025_2Q.shp"
)
REVIEW_PATH = PROJECT_ROOT / "results/location_review.csv"

# 도로명주소 전자지도 (https://business.juso.go.kr 제공하는 주소 → 전자지도, 서울특별시 SHP).
# 용량이 크고 각자 신청해 받는 자료라 저장소에 넣지 않는다. 없으면 OSM 재배치만 한다.
JUSO_DIR = PROJECT_ROOT / "data/raw/juso"
# 자동 보정으로 못 잡는 AED의 위치를 사람이 직접 고친 목록 (data/manual/README.md)
FIXES_PATH = PROJECT_ROOT / "data/manual/location_fixes.csv"
JUSO_BUILDING = JUSO_DIR / "TL_SPBD_BULD.shp"   # 건물 (상세건물명 BULD_NM_DC)
JUSO_ROAD = JUSO_DIR / "TL_SPRD_MANAGE.shp"     # 도로명 코드 → 도로명
JUSO_SIG = JUSO_DIR / "TL_SCCO_SIG.shp"         # 시군구 코드 → 구 이름
JUSO_CRS = 5179  # GRS80 UTM-K. zip에는 GRS80_UTMK.prj 하나만 있어 직접 지정한다
JUSO_ENCODING = "cp949"
# 설치 장소와 맞춰 볼 상세건물명의 최소 글자 수 ("본관"은 되고 "A"는 안 됨)
MIN_NAME_LEN = 2
# 캠퍼스(같은 주소 건물들) 경계에서 이만큼 바깥까지의 OSM 건물도 같은 캠퍼스로 본다
CAMPUS_BUFFER_M = 30
# 좌표가 자기 주소의 건물에서 이보다 멀면 address_far (큰 캠퍼스의 건물 사이 거리보다 넉넉하게)
ADDRESS_FAR_M = 300

# 원래 점에서 이 거리 안에 있는 단지 경계만 같은 단지로 본다
AREA_SEARCH_M = 30
# 재배치 거리 상한. 대단지도 이 안에 들어온다 (실측 p90 ≈ 180m, 최대 ≈ 480m)
MAX_MOVE_M = 600
# 구 경계에서 이 거리 안이면 경계 오차로 보고 gu_mismatch를 달지 않는다
GU_TOLERANCE_M = 100
# 같은 도로의 번지 차이가 이 이하면 붙어 있는 건물로 보고 mixed_address를 달지 않는다
SAME_ROAD_NUMBER_GAP = 20

# 단지 경계로 쓸 OSM 다각형 (아파트 단지, 학교·병원 캠퍼스)
AREA_WHERE = (
    "landuse = 'residential' "
    "OR amenity IN ('school', 'university', 'college', 'hospital')"
)

# "101동앞", "제2관리소(111동)" → 101 / 111.
# "역삼1동 주민센터"(행정동)처럼 앞에 한글이 붙으면 제외, "3동쪽"처럼 방향을 뜻하면 제외
DONG_RE = re.compile(r"(?<![가-힣\d])(\d{1,4})\s*동(?!쪽|측|편|네)")
# "서울특별시 강남구 테헤란로 231", "… 왕십리로 지하 77", "… 도봉산길 86-3" → (구, 도로명, 본번, 부번)
ROAD_RE = re.compile(
    r"^서울특별시\s+(\S+구)\s+(\S+(?:로|길))\s*(?:지하\s*)?(\d+)(?:-(\d+))?"
)
# 전자지도 상세건물명: "101동", "제101동", "235동(상가)" → 101 / 101 / 235
JUSO_DONG_RE = re.compile(r"(?<!\d)(\d{1,4})\s*동")

API_LAT = "api_wgs84Lat"
API_LON = "api_wgs84Lon"
ADDED_FIELDS = [API_LAT, API_LON, "location_source", "location_flags"]

# 서울 위도(37.5°)에서 1도당 거리
M_PER_DEG_LAT = 111_000
M_PER_DEG_LON = 88_200


def meters(a: Point, b: Point) -> float:
    return math.hypot(
        (a.x - b.x) * M_PER_DEG_LON,
        (a.y - b.y) * M_PER_DEG_LAT,
    )


def deg(m: float) -> float:
    """거리(m)를 넉넉하게 위경도 차이로 바꾼다 (검색 범위용)."""
    return m / M_PER_DEG_LON


def dong_number(text: str | None) -> str | None:
    match = DONG_RE.search(text or "")
    return match.group(1) if match else None


def road_key(address: str) -> tuple[str, str, int] | None:
    key = address_key(address)
    return key[:3] if key else None


def address_key(address: str) -> tuple[str, str, int, int] | None:
    """도로명주소 → (구, 도로명, 본번, 부번). 부번이 없으면 0."""
    match = ROAD_RE.match((address or "").replace(",", " "))
    if not match:
        return None
    gu, road, main, sub = match.groups()
    return gu, road, int(main), int(sub or 0)


def juso_dong(detail: str | None) -> str | None:
    match = JUSO_DONG_RE.search(detail or "")
    return match.group(1) if match else None


def read_rows() -> tuple[list[dict], list[str]]:
    if not CSV_PATH.exists():
        raise FileNotFoundError(f"정제 CSV가 없습니다: {CSV_PATH}")

    with CSV_PATH.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        fieldnames = list(reader.fieldnames or [])

    for row in rows:
        # 이미 보정한 CSV면 원본 좌표에서 다시 시작한다
        if row.get(API_LAT) and row.get(API_LON):
            row["wgs84Lat"] = row[API_LAT]
            row["wgs84Lon"] = row[API_LON]
        row["_point"] = Point(float(row["wgs84Lon"]), float(row["wgs84Lat"]))

    base_fields = [f for f in fieldnames if f not in ADDED_FIELDS]
    return rows, base_fields + ADDED_FIELDS


# ---------------------------------------------------------------- 1. 동 단위 재배치

def load_osm():
    if not PBF_PATH.exists():
        raise FileNotFoundError(
            f"OSM 파일이 없습니다: {PBF_PATH} (Valhalla 준비 단계에서 받는다)"
        )

    buildings = pyogrio.read_dataframe(
        PBF_PATH,
        layer="multipolygons",
        columns=["name"],
        where="building IS NOT NULL AND name IS NOT NULL",
    )
    areas = pyogrio.read_dataframe(
        PBF_PATH,
        layer="multipolygons",
        columns=["name"],
        where=AREA_WHERE,
    )
    return buildings, areas


@dataclass
class JusoBuilding:
    detail: str  # 상세건물명 ("101동", "본관", 없으면 "")
    point: Point  # 건물 안의 대표점 (WGS84)
    shape: BaseGeometry  # 건물 경계 (WGS84)


Juso = dict  # {(구, 도로명, 본번, 부번): [JusoBuilding, ...]}


def juso_available() -> bool:
    return all(p.exists() for p in (JUSO_BUILDING, JUSO_ROAD, JUSO_SIG))


def load_juso() -> Juso | None:
    """도로명주소 전자지도의 건물을 주소별로 묶는다. 파일이 없으면 None."""
    if not juso_available():
        return None

    def read(path, columns, **kw):
        with warnings.catch_warnings():
            # 전자지도 다각형 일부의 꼭짓점 순서 경고. GDAL이 바로잡아 읽으므로 결과에는 영향 없음
            warnings.filterwarnings("ignore", message=".*invalid winding order.*")
            return pyogrio.read_dataframe(path, encoding=JUSO_ENCODING, columns=columns, **kw)

    sig = read(JUSO_SIG, ["SIG_CD", "SIG_KOR_NM"], read_geometry=False)
    gu_names = dict(zip(sig["SIG_CD"], sig["SIG_KOR_NM"]))
    roads = read(JUSO_ROAD, ["SIG_CD", "RN_CD", "RN"], read_geometry=False)
    road_names = dict(zip(zip(roads["SIG_CD"], roads["RN_CD"]), roads["RN"]))

    columns = ["SIG_CD", "RN_CD", "BULD_MNNM", "BULD_SLNO", "BULD_NM_DC"]
    gdf = read(JUSO_BUILDING, columns).set_crs(JUSO_CRS, allow_override=True)
    points = gdf.geometry.representative_point().to_crs(4326)  # 미터 좌표에서 구해야 건물 안에 찍힌다
    shapes = gdf.geometry.to_crs(4326)

    juso: Juso = defaultdict(list)
    for (sig_cd, rn_cd, main, sub, detail), point, shape in zip(
        gdf[columns].itertuples(index=False, name=None), points, shapes
    ):
        gu, road = gu_names.get(sig_cd), road_names.get((sig_cd, rn_cd))
        if gu and road:
            juso[(gu, road, int(main), int(sub))].append(
                JusoBuilding(detail.strip() if isinstance(detail, str) else "", point, shape)
            )
    return dict(juso)


def address_buildings(juso: Juso, row: dict) -> list[JusoBuilding]:
    return juso.get(address_key(row.get("buildAddress")), [])


def try_move(row: dict, target: Point, source: str, stats: Counter, prefix: str) -> bool:
    moved = meters(row["_point"], target)
    if moved > MAX_MOVE_M:
        stats[f"{prefix}_too_far"] += 1
        return False
    row["_point"] = target
    row["location_source"] = source
    row["_moved_m"] = round(moved)
    stats[f"{prefix}_relocated"] += 1
    return True


def relocate_dongs_juso(rows: list[dict], stats: Counter, juso: Juso | None) -> None:
    """아파트 "101동" AED → 주소가 같은 건물 중 상세건물명이 101동인 건물."""
    if juso is None:
        return
    for row in rows:
        if "gu_mismatch" in row["_flags"]:
            continue  # 원래 점부터 의심스러우면 주소도 믿기 어렵다 (OSM 재배치와 같은 기준)
        dong = dong_number(row.get("buildPlace"))
        if not dong:
            continue
        buildings = address_buildings(juso, row)
        if not buildings:
            stats["juso_no_address"] += 1
            continue
        hits = [b for b in buildings if juso_dong(b.detail) == dong]
        if len(hits) != 1:
            stats["juso_ambiguous" if hits else "juso_no_dong"] += 1
            continue
        try_move(row, hits[0].point, "juso_building", stats, "juso")


def _compact(text: str | None) -> str:
    return re.sub(r"\s+", "", text or "")


def named_building(place: str | None, buildings: list[JusoBuilding]) -> JusoBuilding | None:
    """설치 장소 문구에 상세건물명("본관", "제2별관", "체육관")이 들어 있는 건물이 딱 하나면 그 건물."""
    place = _compact(place)
    names = {
        n for n in (_compact(b.detail) for b in buildings)
        if len(n) >= MIN_NAME_LEN and not n.isdigit()  # "101", "324"는 호수·층과 헷갈린다
    }
    hits = {n for n in names if n in place}
    # "제1별관"과 "별관"이 둘 다 들어 있으면 긴 쪽만 본다
    hits = {n for n in hits if not any(n != m and n in m for m in hits)}
    if len(hits) != 1:
        return None
    name = hits.pop()
    matched = [b for b in buildings if _compact(b.detail) == name]
    return matched[0] if len(matched) == 1 else None


def named_building_of(row: dict, buildings: list[JusoBuilding]) -> JusoBuilding | None:
    # 기관명("OO아파트관리사무소")까지 보면 단지의 AED가 모두 관리사무소로 끌려가므로 설치 장소만 본다
    return named_building(row.get("buildPlace"), buildings)


def relocate_named_buildings(rows: list[dict], stats: Counter, juso: Juso | None) -> None:
    """한 주소에 건물이 여럿인 캠퍼스·관공서 AED → 설치 장소에 적힌 이름의 건물."""
    if juso is None:
        return
    for row in rows:
        if row["location_source"] != "api" or "gu_mismatch" in row["_flags"]:
            continue
        if dong_number(row.get("buildPlace")):
            continue  # 아파트 동은 위에서 처리했다 ("1동"이 "101동"에 들어 있는 오인 방지)
        buildings = address_buildings(juso, row)
        if len(buildings) < 2:
            continue
        target = named_building_of(row, buildings)
        if target is None:
            continue
        stats["named_candidates"] += 1
        if target.shape.covers(row["_point"]):
            continue  # 이미 그 건물 안에 있다
        try_move(row, target.point, "juso_building", stats, "named")


def relocate_mixed_address(rows: list[dict], stats: Counter, juso: Juso | None) -> None:
    """주소가 다른 AED가 한 점에 겹쳐 있으면, 그 점이 자기 주소 건물이 아닌 AED를 자기 주소 건물로."""
    if juso is None:
        return
    for group in mixed_address_groups(rows):
        for row in group:
            if row["location_source"] != "api" or "gu_mismatch" in row["_flags"]:
                continue
            stats["mixed_candidates"] += 1
            buildings = address_buildings(juso, row)
            if not buildings:
                stats["mixed_no_address"] += 1
                continue
            if any(b.shape.covers(row["_point"]) for b in buildings):
                continue  # 이 점이 원래 이 AED 주소의 건물이다
            main = max(buildings, key=lambda b: b.shape.area)  # 주소에 건물이 여럿이면 가장 큰 건물
            try_move(row, main.point, "juso_address", stats, "mixed")


def relocate_named_buildings_osm(
    rows: list[dict], stats: Counter, juso: Juso | None, osm=None
) -> None:
    """전자지도에 건물 이름이 없는 캠퍼스(예: 숭실대): 그 주소의 전자지도 건물 범위 안에 있는
    OSM 건물 이름으로 맞춘다. 범위는 전자지도가 정하므로 이웃 캠퍼스의 같은 이름 건물은 후보가 아니다."""
    if juso is None:
        return
    buildings, _ = osm if osm is not None else load_osm()
    tree = STRtree(list(buildings.geometry))
    names = list(buildings["name"])
    geoms = list(buildings.geometry)

    for row in rows:
        if row["location_source"] != "api" or "gu_mismatch" in row["_flags"]:
            continue
        if dong_number(row.get("buildPlace")):
            continue
        campus = address_buildings(juso, row)
        if len(campus) < 2:
            continue
        # 건물마다 먼저 넓힌 뒤 합친다 (전자지도에 꼬인 다각형이 있어 그대로 합치면 실패한다)
        area = unary_union([b.shape.buffer(deg(CAMPUS_BUFFER_M)) for b in campus])
        candidates = [
            JusoBuilding(names[i], geoms[i].representative_point(), geoms[i])
            for i in tree.query(area)
            if area.contains(geoms[i].representative_point())
        ]
        target = named_building_of(row, candidates)
        if target is None:
            continue
        stats["osm_named_candidates"] += 1
        if target.shape.covers(row["_point"]):
            continue
        try_move(row, target.point, "osm_building", stats, "osm_named")


def relocate_dongs(rows: list[dict], stats: Counter, osm=None) -> None:
    buildings, areas = osm if osm is not None else load_osm()
    print(f"OSM 이름 있는 건물: {len(buildings):,} / 단지 경계: {len(areas):,}")

    b_geoms = list(buildings.geometry)
    b_dongs = [dong_number(n) for n in buildings["name"]]
    a_geoms = list(areas.geometry)
    b_tree = STRtree(b_geoms)
    a_tree = STRtree(a_geoms)

    for row in rows:
        if "gu_mismatch" in row["_flags"]:
            continue  # 원래 점부터 의심스러우면 그 근처 단지도 믿을 수 없다

        dong = dong_number(row.get("buildPlace"))
        if not dong:
            continue
        stats["dong_candidates"] += 1
        if row["location_source"] != "api":
            continue  # 도로명주소로 이미 옮겼다

        p = row["_point"]
        near = [
            a_geoms[i] for i in a_tree.query(p.buffer(deg(AREA_SEARCH_M)))
            if a_geoms[i].distance(p) * M_PER_DEG_LON <= AREA_SEARCH_M
        ]
        if not near:
            stats["dong_no_area"] += 1
            continue

        # 점을 감싸는 단지가 여럿이면(구역 안의 단지) 가장 작은 것
        area = min(near, key=lambda g: g.area)
        hits = [
            b_geoms[i] for i in b_tree.query(area)
            if b_dongs[i] == dong
            and area.contains(b_geoms[i].representative_point())
        ]
        if len(hits) != 1:
            stats["dong_ambiguous" if hits else "dong_no_building"] += 1
            continue

        target = hits[0].representative_point()
        moved = meters(p, target)
        if moved > MAX_MOVE_M:
            stats["dong_too_far"] += 1
            continue

        row["_point"] = target
        row["location_source"] = "osm_building"
        row["_moved_m"] = round(moved)
        stats["dong_relocated"] += 1


# ---------------------------------------------------------------- 2. 위치 의심 표시

def flag_gu_mismatch(rows: list[dict], stats: Counter) -> None:
    gdf = gpd.read_file(SHAPE_PATH).to_crs(4326)
    districts = dict(zip(gdf["SIGUNGU_NM"].str.strip(), gdf.geometry))

    for row in rows:
        address = row.get("buildAddress") or ""
        named = [gu for gu in districts if gu in address]
        if len(named) != 1:
            continue  # 03_load_aed와 같은 기준: 주소로 구를 확정할 수 없으면 판단하지 않는다

        geom = districts[named[0]]
        p = row["_point"]
        if geom.covers(p):
            continue
        if geom.distance(p) * M_PER_DEG_LON <= GU_TOLERANCE_M:
            continue

        row["_flags"].append("gu_mismatch")
        actual = [gu for gu, g in districts.items() if g.covers(p)]
        row["_note"] = f"주소는 {named[0]}, 좌표는 {actual[0] if actual else '서울 밖'}"
        stats["gu_mismatch"] += 1


def apply_location_fixes(rows: list[dict], stats: Counter, path: Path = FIXES_PATH) -> None:
    """사람이 확인해 적은 좌표로 옮긴다 (location_source=manual_fix). 자동 보정보다 우선한다."""
    if not path.exists():
        return
    by_serial = {row["serialSeq"]: row for row in rows}
    with path.open(encoding="utf-8", newline="") as f:
        for fix in csv.DictReader(f):
            row = by_serial.get(fix["serialSeq"])
            if row is None:
                # 공공데이터에서 사라졌거나 번호가 바뀐 AED. 멈추지 않고 알린다
                print(f"⚠ 위치 수정 목록의 AED가 없습니다: {fix['serialSeq']}")
                stats["fix_missing"] += 1
                continue
            target = Point(float(fix["wgs84Lon"]), float(fix["wgs84Lat"]))
            row["_moved_m"] = round(meters(row["_point"], target))
            row["_point"] = target
            row["location_source"] = "manual_fix"
            stats["fix_applied"] += 1


def mixed_address_groups(rows: list[dict]) -> list[list[dict]]:
    """같은 점에 주소(도로·번지)가 다른 AED가 함께 있는 묶음. 같은 도로의 붙은 번지는 한 건물로 본다."""
    by_point = defaultdict(list)
    for row in rows:
        by_point[(row["_point"].x, row["_point"].y)].append(row)

    groups = []
    for group in by_point.values():
        if len(group) < 2:
            continue

        keys = {road_key(r.get("buildAddress") or "") for r in group}
        keys.discard(None)
        roads = {(gu, road) for gu, road, _ in keys}

        if len(roads) == 1:
            numbers = [n for _, _, n in keys]
            if max(numbers) - min(numbers) <= SAME_ROAD_NUMBER_GAP:
                continue
        elif len(roads) == 0:
            continue
        groups.append(group)
    return groups


def flag_mixed_address(rows: list[dict], stats: Counter) -> None:
    for group in mixed_address_groups(rows):
        stats["mixed_address_points"] += 1
        for row in group:
            row["_flags"].append("mixed_address")
            row["_note"] = row.get("_note") or (
                "같은 점에 주소가 다른 AED " + str(len(group)) + "대"
            )
            stats["mixed_address"] += 1


def flag_address_far(rows: list[dict], stats: Counter, juso: Juso | None) -> None:
    """좌표가 자기 주소의 건물(전자지도)에서 멀리 떨어진 AED. 좌표·주소 중 무엇이 틀렸는지 몰라 옮기지 않는다."""
    if juso is None:
        return
    for row in rows:
        if row["location_source"] != "api":
            continue  # 옮긴 AED는 주소 건물(또는 같은 단지)로 간 것이다
        buildings = address_buildings(juso, row)
        if not buildings:
            continue
        far = min(b.shape.distance(row["_point"]) for b in buildings) * M_PER_DEG_LON
        if far <= ADDRESS_FAR_M:
            continue
        row["_flags"].append("address_far")
        row["_note"] = row.get("_note") or f"주소의 건물에서 약 {round(far, -1):.0f}m"
        stats["address_far"] += 1


# ---------------------------------------------------------------- 저장

def write_csv(rows: list[dict], fieldnames: list[str]) -> None:
    tmp = CSV_PATH.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(CSV_PATH)


def write_review(rows: list[dict]) -> int:
    review = [r for r in rows if r["location_flags"]]
    REVIEW_PATH.parent.mkdir(parents=True, exist_ok=True)
    columns = ["serialSeq", "org", "buildAddress", "buildPlace",
               "wgs84Lat", "wgs84Lon", "location_flags", "note"]
    with REVIEW_PATH.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for r in sorted(review, key=lambda r: (r["location_flags"], r["wgs84Lat"], r["wgs84Lon"])):
            writer.writerow({**r, "note": r.get("_note", "")})
    return len(review)


def main() -> None:
    parser = argparse.ArgumentParser(description="AED 좌표 보정 및 위치 의심 표시")
    parser.add_argument("--apply", action="store_true",
                        help="data/clean/aed.csv를 갱신하고 검토 목록을 저장합니다.")
    args = parser.parse_args()

    rows, fieldnames = read_rows()
    for row in rows:
        row[API_LAT] = row["wgs84Lat"]
        row[API_LON] = row["wgs84Lon"]
        row["location_source"] = "api"
        row["_flags"] = []

    stats = Counter()
    juso = load_juso()
    if juso is None:
        print(f"도로명주소 전자지도 없음 ({JUSO_DIR}) → OSM 재배치만 합니다")
    else:
        print(f"도로명주소 전자지도 주소: {len(juso):,}")

    # 구 판정은 원본 좌표로 먼저 한다 (재배치 대상에서 의심 좌표를 빼기 위해)
    flag_gu_mismatch(rows, stats)
    # 수동 추가 AED는 사람이 건물 좌표를 직접 넣었으므로 자동 재배치하지 않는다
    auto = [row for row in rows if row.get("data_source") != "manual"]
    relocate_dongs_juso(auto, stats, juso)
    relocate_named_buildings(auto, stats, juso)
    osm = load_osm()
    relocate_dongs(auto, stats, osm)
    relocate_named_buildings_osm(auto, stats, juso, osm)
    relocate_mixed_address(auto, stats, juso)
    apply_location_fixes(rows, stats)
    # 겹침 판정은 재배치 뒤 좌표로 한다 (동별로 흩어진 AED는 더 이상 겹치지 않는다)
    flag_mixed_address(rows, stats)
    flag_address_far(rows, stats, juso)

    for row in rows:
        if row["location_source"] != "api":
            row["wgs84Lat"] = f"{row['_point'].y:.10f}"
            row["wgs84Lon"] = f"{row['_point'].x:.10f}"
        row["location_flags"] = ";".join(dict.fromkeys(row["_flags"]))

    shared_before = Counter((r[API_LAT], r[API_LON]) for r in rows)
    shared_after = Counter((r["wgs84Lat"], r["wgs84Lon"]) for r in rows)
    moved = sorted(r["_moved_m"] for r in rows if "_moved_m" in r)

    print("=" * 50)
    print("AED 위치 보정 결과")
    print("=" * 50)
    print(f"AED: {len(rows):,}건")
    print(f"동 번호가 있는 AED: {stats['dong_candidates']:,}건")
    if moved:
        print(f"  이동 거리 중앙값 {moved[len(moved) // 2]}m, 최대 {moved[-1]}m")
    if juso is not None:
        print(f"  도로명주소 동 건물로 재배치: {stats['juso_relocated']:,}건")
        print(f"    주소가 전자지도에 없음: {stats['juso_no_address']:,}건 / "
              f"주소 안에 그 동 없음: {stats['juso_no_dong']:,}건 / "
              f"같은 동이 여럿: {stats['juso_ambiguous']:,}건 / "
              f"{MAX_MOVE_M}m 초과: {stats['juso_too_far']:,}건")
    print(f"  OSM 동 건물로 재배치: {stats['dong_relocated']:,}건")
    print(f"  단지 경계 없음: {stats['dong_no_area']:,}건")
    print(f"  단지 안에 그 동 건물 없음(OSM 미기재): {stats['dong_no_building']:,}건")
    print(f"  같은 동 이름 건물이 여럿: {stats['dong_ambiguous']:,}건")
    print(f"  이동 거리 {MAX_MOVE_M}m 초과로 보류: {stats['dong_too_far']:,}건")
    print(f"다른 AED와 좌표가 겹치는 AED: "
          f"{sum(n for n in shared_before.values() if n > 1):,}건 → "
          f"{sum(n for n in shared_after.values() if n > 1):,}건")
    print(f"gu_mismatch: {stats['gu_mismatch']:,}건")
    if juso is not None:
        print(f"설치 장소의 건물 이름(본관·별관 등)으로 재배치: {stats['named_relocated']:,}건 "
              f"(후보 {stats['named_candidates']:,}건, {MAX_MOVE_M}m 초과 {stats['named_too_far']:,}건)")
        print(f"전자지도에 이름 없는 캠퍼스, OSM 건물 이름으로 재배치: {stats['osm_named_relocated']:,}건 "
              f"(후보 {stats['osm_named_candidates']:,}건, {MAX_MOVE_M}m 초과 {stats['osm_named_too_far']:,}건)")
        print(f"주소가 다른 AED와 겹쳐 자기 주소 건물로 재배치: {stats['mixed_relocated']:,}건 "
              f"(후보 {stats['mixed_candidates']:,}건, 주소 없음 {stats['mixed_no_address']:,}건, "
              f"{MAX_MOVE_M}m 초과 {stats['mixed_too_far']:,}건)")
    print(f"위치 수정 목록 적용: {stats['fix_applied']:,}건 (목록에 있지만 AED 없음 {stats['fix_missing']:,}건)")
    print(f"mixed_address: {stats['mixed_address']:,}건 ({stats['mixed_address_points']:,}개 지점)")
    if juso is not None:
        print(f"address_far(주소 건물에서 {ADDRESS_FAR_M}m 넘게 떨어짐): {stats['address_far']:,}건")

    if not args.apply:
        print("\n미리보기 완료. 파일은 변경하지 않았습니다. 적용하려면 --apply")
        return

    write_csv(rows, fieldnames)
    count = write_review(rows)
    print(f"\n저장: {CSV_PATH}")
    print(f"검토 목록: {REVIEW_PATH} ({count:,}건)")


if __name__ == "__main__":
    main()
