"""02_refine_location: 동 번호·주소 해석, 동 재배치, 위치 의심 표시, 04 등시선 재생성 판정."""

import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point, box

ROOT = Path(__file__).resolve().parents[1]
PIPELINE_DIR = ROOT / "pipeline"
if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, PIPELINE_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


refine = _load("pipeline_02_refine_location_test", "02_refine_location.py")
isochrone = _load("pipeline_04_isochrone_test", "04_isochrone.py")


@pytest.mark.parametrize("text, expected", [
    ("101동앞", "101"),
    ("108동 2호 경비실내", "108"),
    ("제2관리소(111동)", "111"),
    ("212동 211동 사이 휘트니스센터", "212"),
    ("역삼1동 주민센터", None),     # 행정동 이름
    ("동네 놀이터", None),
    ("관리사무소", None),
    ("", None),
    (None, None),
])
def test_dong_number(text, expected):
    assert refine.dong_number(text) == expected


@pytest.mark.parametrize("address, expected", [
    ("서울특별시 강남구 테헤란로 231", ("강남구", "테헤란로", 231)),
    ("서울특별시 서초구 신반포로23길 41 (잠원동, 신반포2지구아파트)", ("서초구", "신반포로23길", 41)),
    ("서울특별시 마포구 마포대로 지하92, 공덕역 (도화동)", ("마포구", "마포대로", 92)),
    ("서울특별시 성동구 왕십리로 지하 77", ("성동구", "왕십리로", 77)),
    ("서울특별시 도봉구 도봉산길 86-3", ("도봉구", "도봉산길", 86)),
    ("경기도 가평군 운악리", None),
])
def test_road_key(address, expected):
    assert refine.road_key(address) == expected


@pytest.mark.parametrize("address, expected", [
    ("서울특별시 서초구 신반포로23길 41 (잠원동, 신반포2지구아파트)", ("서초구", "신반포로23길", 41, 0)),
    ("서울특별시 도봉구 도봉산길 86-3", ("도봉구", "도봉산길", 86, 3)),
    ("서울특별시 성동구 왕십리로 지하 77", ("성동구", "왕십리로", 77, 0)),
    ("경기도 가평군 운악리", None),
    (None, None),
])
def test_address_key(address, expected):
    assert refine.address_key(address) == expected


@pytest.mark.parametrize("detail, expected", [
    ("101동", "101"),
    ("제101동", "101"),       # 앞에 "제"가 붙어도 동 번호
    ("235동(상가)", "235"),
    ("가동", None),
    ("", None),
    (None, None),
])
def test_juso_dong(detail, expected):
    assert refine.juso_dong(detail) == expected


def _row(lon, lat, address="서울특별시 중구 세종대로 110", place=""):
    return {
        "buildAddress": address,
        "buildPlace": place,
        "_point": Point(lon, lat),
        "_flags": [],
        "location_source": "api",
    }


def test_mixed_address_flags_different_roads_only():
    rows = [
        _row(127.0, 37.5, "서울특별시 용산구 이태원로 22"),
        _row(127.0, 37.5, "서울특별시 동작구 현충로 210"),
        # 같은 도로의 붙은 번지는 한 건물로 본다
        _row(127.1, 37.5, "서울특별시 구로구 금오로 865"),
        _row(127.1, 37.5, "서울특별시 구로구 금오로 867"),
        # 혼자 있는 점은 비교 대상이 없다
        _row(127.2, 37.5, "서울특별시 중구 세종대로 110"),
    ]
    stats = Counter()
    refine.flag_mixed_address(rows, stats)

    assert [r["_flags"] for r in rows] == [
        ["mixed_address"], ["mixed_address"], [], [], [],
    ]
    assert stats["mixed_address_points"] == 1


def _fake_osm(monkeypatch, buildings, areas):
    def fake():
        return (
            gpd.GeoDataFrame({"name": [n for n, _ in buildings]},
                             geometry=[g for _, g in buildings], crs=4326),
            gpd.GeoDataFrame({"name": ["단지"] * len(areas)}, geometry=areas, crs=4326),
        )
    monkeypatch.setattr(refine, "load_osm", fake)


# 약 400m × 400m 단지. 원래 점은 단지 가운데
COMPLEX = box(127.000, 37.500, 127.0045, 37.5036)
CENTER = (127.00225, 37.5018)


def test_relocates_to_unique_dong_in_same_complex(monkeypatch):
    target = box(127.0040, 37.5030, 127.0042, 37.5032)
    _fake_osm(monkeypatch, [
        ("101동", target),
        ("102동", box(127.0005, 37.5005, 127.0007, 37.5007)),
        # 이웃 단지의 101동은 후보가 아니다
        ("101동", box(127.0100, 37.5100, 127.0102, 37.5102)),
    ], [COMPLEX])

    row = _row(*CENTER, place="101동앞")
    stats = Counter()
    refine.relocate_dongs([row], stats)

    assert row["location_source"] == "osm_building"
    assert target.contains(row["_point"])
    assert stats["dong_relocated"] == 1


def test_does_not_relocate_when_dong_is_ambiguous(monkeypatch):
    _fake_osm(monkeypatch, [
        ("101동", box(127.0040, 37.5030, 127.0042, 37.5032)),
        ("101동", box(127.0005, 37.5005, 127.0007, 37.5007)),
    ], [COMPLEX])

    row = _row(*CENTER, place="101동앞")
    stats = Counter()
    refine.relocate_dongs([row], stats)

    assert row["location_source"] == "api"
    assert row["_point"] == Point(*CENTER)
    assert stats["dong_ambiguous"] == 1


def test_does_not_relocate_outside_any_complex_or_suspicious_point(monkeypatch):
    _fake_osm(monkeypatch, [("101동", box(127.0040, 37.5030, 127.0042, 37.5032))], [COMPLEX])

    outside = _row(127.05, 37.55, place="101동앞")
    suspicious = _row(*CENTER, place="101동앞")
    suspicious["_flags"].append("gu_mismatch")
    stats = Counter()
    refine.relocate_dongs([outside, suspicious], stats)

    assert outside["location_source"] == "api"
    assert suspicious["location_source"] == "api"
    assert stats["dong_no_area"] == 1


# ---------------------------------------------------------------- 도로명주소 전자지도 재배치

ADDR = "서울특별시 서초구 신반포로23길 41 (잠원동, 신반포2지구아파트)"
KEY = ("서초구", "신반포로23길", 41, 0)


def _bld(detail, x, y, size=0.0002):
    """(x, y)를 왼쪽 아래 꼭짓점으로 하는 작은 건물. 대표점은 가운데."""
    shape = box(x, y, x + size, y + size)
    return refine.JusoBuilding(detail, shape.centroid, shape)


def _dong(juso, row):
    stats = Counter()
    refine.relocate_dongs_juso([row], stats, juso)
    return stats


def test_juso_relocates_to_unique_dong_of_same_address():
    target = _bld("105동", 127.0040, 37.5030)
    juso = {KEY: [target, _bld("106동", 127.0005, 37.5005)]}

    row = _row(*CENTER, address=ADDR, place="105동 경비실")
    stats = _dong(juso, row)

    assert row["location_source"] == "juso_building"
    assert row["_point"] == target.point
    assert stats["juso_relocated"] == 1


@pytest.mark.parametrize("buildings, address, stat", [
    ([_bld("106동", 127.004, 37.503)], ADDR, "juso_no_dong"),                    # 주소 안에 그 동이 없음
    ([_bld("105동", 127.004, 37.503), _bld("제105동", 127.001, 37.501)], ADDR, "juso_ambiguous"),
    ([_bld("105동", 127.004, 37.503)], "서울특별시 중구 세종대로 110", "juso_no_address"),
    ([_bld("105동", 127.05, 37.55)], ADDR, "juso_too_far"),                     # 600m 넘게 떨어짐
])
def test_juso_keeps_point_when_no_single_match(buildings, address, stat):
    row = _row(*CENTER, address=address, place="105동앞")
    stats = _dong({KEY: buildings}, row)

    assert row["location_source"] == "api"
    assert row["_point"] == Point(*CENTER)
    assert stats[stat] == 1


def test_juso_skips_suspicious_point():
    row = _row(*CENTER, address=ADDR, place="105동앞")
    row["_flags"].append("gu_mismatch")
    _dong({KEY: [_bld("105동", 127.004, 37.503)]}, row)
    assert row["location_source"] == "api"


def test_without_juso_files_falls_back_to_osm(monkeypatch, tmp_path):
    monkeypatch.setattr(refine, "JUSO_BUILDING", tmp_path / "missing.shp")
    assert refine.load_juso() is None

    row = _row(*CENTER, address=ADDR, place="105동앞")
    for step in (refine.relocate_dongs_juso, refine.relocate_named_buildings,
                 refine.relocate_mixed_address, refine.flag_address_far):
        step([row], Counter(), None)  # 파일이 없어도 멈추지 않는다
    assert row["location_source"] == "api" and row["_flags"] == []


def test_osm_does_not_move_aed_already_moved_by_juso(monkeypatch):
    _fake_osm(monkeypatch, [("101동", box(127.0040, 37.5030, 127.0042, 37.5032))], [COMPLEX])
    moved = Point(127.0010, 37.5010)
    row = _row(*CENTER, place="101동앞")
    row["_point"], row["location_source"] = moved, "juso_building"
    stats = Counter()
    refine.relocate_dongs([row], stats)

    assert row["_point"] == moved
    assert stats["dong_candidates"] == 1 and stats["dong_relocated"] == 0


# ---------------------------------------------------------------- 건물 이름(본관·별관) 재배치

GU_OFFICE = ("강남구", "학동로", 426, 0)
GU_ADDR = "서울특별시 강남구 학동로 426"


@pytest.mark.parametrize("place, expected", [
    ("강남구청 제2별관 로비", "제2별관"),
    ("본관4층", "본관"),
    ("제1별관 3층", "제1별관"),  # "별관"이 있어도 더 긴 "제1별관"을 고른다
    ("주차장", None),
    ("본관과 제2별관 사이", None),  # 두 건물이 다 적혀 있으면 정하지 않는다
])
def test_named_building(place, expected):
    buildings = [_bld(n, 127.0 + i * 0.001, 37.5) for i, n in enumerate(["본관", "별관", "제1별관", "제2별관", "A"])]
    hit = refine.named_building(place, buildings)
    assert (hit.detail if hit else None) == expected


def test_relocate_named_building_moves_only_when_outside_target():
    annex = _bld("제2별관", 127.0040, 37.5030)
    main = _bld("본관", 127.0020, 37.5016, size=0.0005)  # CENTER가 이 건물 안
    juso = {GU_OFFICE: [main, annex]}
    to_annex = _row(*CENTER, address=GU_ADDR, place="제2별관 로비")
    in_main = _row(*CENTER, address=GU_ADDR, place="본관 1층")
    apartment = _row(*CENTER, address=GU_ADDR, place="101동 관리사무소")  # 동 번호가 있으면 건너뜀
    stats = Counter()
    refine.relocate_named_buildings([to_annex, in_main, apartment], stats, juso)

    assert to_annex["location_source"] == "juso_building" and to_annex["_point"] == annex.point
    assert in_main["location_source"] == "api"
    assert apartment["location_source"] == "api"
    assert stats["named_relocated"] == 1


def test_named_building_ignores_numeric_names():
    # OSM에는 "101", "324" 같은 숫자 이름 건물이 있다. "101호"와 헷갈리면 안 된다
    assert refine.named_building("101호 앞", [_bld("101", 127.0, 37.5), _bld("본관", 127.001, 37.5)]) is None


def test_osm_names_inside_campus_without_juso_names():
    # 전자지도 캠퍼스(같은 주소 건물 두 개)에는 이름이 없고, OSM에만 이름이 있다
    campus = [_bld("", 127.0000, 37.5000, size=0.001), _bld("", 127.0010, 37.5000, size=0.001)]
    juso = {GU_OFFICE: campus}
    dorm = box(127.0015, 37.5005, 127.0018, 37.5008)        # 캠퍼스 안의 레지던스홀
    other = box(127.0300, 37.5300, 127.0303, 37.5303)       # 다른 캠퍼스의 같은 이름 건물
    library = box(127.0002, 37.5002, 127.0004, 37.5004)
    buildings = gpd.GeoDataFrame({"name": ["레지던스홀", "레지던스홀", "중앙도서관"]},
                                 geometry=[dorm, other, library], crs=4326)
    osm = (buildings, gpd.GeoDataFrame({"name": []}, geometry=[], crs=4326))

    row = _row(127.0001, 37.5001, address=GU_ADDR, place="레지던스홀 1층")
    stats = Counter()
    refine.relocate_named_buildings_osm([row], stats, juso, osm)

    assert row["location_source"] == "osm_building"
    assert dorm.contains(row["_point"])
    assert stats["osm_named_relocated"] == 1


# ---------------------------------------------------------------- 주소가 다른 AED 겹침, 주소에서 먼 좌표

def test_mixed_address_moves_aed_whose_point_is_not_its_building():
    here = _bld("", 127.0020, 37.5016, size=0.0005)  # 겹친 점(CENTER)이 있는 건물 = A 주소
    elsewhere = _bld("", 127.0040, 37.5030)  # B 주소의 건물
    a_key, b_key = ("용산구", "이태원로", 22, 0), ("동작구", "현충로", 210, 0)
    juso = {a_key: [here], b_key: [elsewhere]}
    a = _row(*CENTER, "서울특별시 용산구 이태원로 22")
    b = _row(*CENTER, "서울특별시 동작구 현충로 210")
    stats = Counter()
    refine.relocate_mixed_address([a, b], stats, juso)

    assert a["location_source"] == "api"
    assert b["location_source"] == "juso_address" and b["_point"] == elsewhere.point
    assert stats["mixed_relocated"] == 1

    refine.flag_mixed_address([a, b], stats)  # 흩어졌으니 더 이상 겹침 표시가 없다
    assert a["_flags"] == [] and b["_flags"] == []


def test_flag_address_far_only_for_unmoved_far_points():
    juso = {KEY: [_bld("", 127.0020, 37.5016)]}
    near = _row(*CENTER, address=ADDR)
    far = _row(127.0100, 37.5016, address=ADDR)  # 약 700m 떨어짐
    moved = _row(127.0100, 37.5016, address=ADDR)
    moved["location_source"] = "osm_building"
    stats = Counter()
    refine.flag_address_far([near, far, moved], stats, juso)

    assert near["_flags"] == [] and moved["_flags"] == []
    assert far["_flags"] == ["address_far"]
    assert stats["address_far"] == 1


# ---------------------------------------------------------------- 04: 좌표가 바뀐 AED 재생성

def _success(serial, lat, lon):
    return json.dumps({"status": "success", "aed": {"serialSeq": serial, "lat": lat, "lon": lon}}) + "\n"


def test_drop_moved_results_removes_only_moved_aeds(tmp_path):
    path = tmp_path / "iso.jsonl"
    path.write_text(
        _success("A", 37.5, 127.0)
        + _success("B", 37.5, 127.0)
        + _success("GONE", 37.5, 127.0)  # CSV에 없는 AED는 건드리지 않는다
        + "{broken\n",
        encoding="utf-8",
    )
    rows = [
        {"serialSeq": "A", "wgs84Lat": "37.5", "wgs84Lon": "127.0"},
        {"serialSeq": "B", "wgs84Lat": "37.5012", "wgs84Lon": "127.0"},  # 재배치됨
    ]

    assert isochrone.drop_moved_results(path, rows) == 1
    assert isochrone.load_processed_ids(path) == {"A", "GONE"}
    assert "{broken" in path.read_text(encoding="utf-8")
    # 다시 돌려도 더 지울 것이 없다
    assert isochrone.drop_moved_results(path, rows) == 0


def test_drop_moved_results_without_file(tmp_path):
    assert isochrone.drop_moved_results(tmp_path / "none.jsonl", []) == 0


# ---------------------------------------------------------------- 위치 수정 목록 (data/manual/location_fixes.csv)

def test_location_fixes_override_and_warn_missing(tmp_path, capsys):
    path = tmp_path / "location_fixes.csv"
    path.write_text(
        "serialSeq,wgs84Lat,wgs84Lon,reason,checked_at\n"
        "A1,37.4956317,126.9570181,박물관 건물,2026-12-01\n"
        "GONE,37.5,127.0,사라진 AED,2026-12-01\n",
        encoding="utf-8",
    )
    row = _row(*CENTER)
    row["serialSeq"] = "A1"
    row["location_source"] = "juso_building"  # 자동 보정보다 우선한다
    stats = Counter()
    refine.apply_location_fixes([row], stats, path)

    assert row["location_source"] == "manual_fix"
    assert row["_point"] == Point(126.9570181, 37.4956317)
    assert stats["fix_applied"] == 1 and stats["fix_missing"] == 1
    assert "GONE" in capsys.readouterr().out


def test_repository_location_fixes_are_valid():
    import csv as _csv
    with refine.FIXES_PATH.open(encoding="utf-8", newline="") as f:
        fixes = list(_csv.DictReader(f))
    assert fixes, "위치 수정 목록이 비어 있다"
    for fix in fixes:
        lat, lon = float(fix["wgs84Lat"]), float(fix["wgs84Lon"])
        assert 37.4 < lat < 37.72 and 126.76 < lon < 127.19  # 서울
        assert fix["reason"] and fix["checked_at"]
