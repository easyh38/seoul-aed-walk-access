"""02_clean: 공공데이터에 없는 AED 수동 추가 (data/manual/aed_additions.csv)."""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PIPELINE_DIR = ROOT / "pipeline"
if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))

spec = importlib.util.spec_from_file_location("pipeline_02_clean_manual_test", PIPELINE_DIR / "02_clean.py")
clean = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = clean
spec.loader.exec_module(clean)

HEADER = "serialSeq,org,buildAddress,buildPlace,wgs84Lat,wgs84Lon,source,checked_at\n"
ROW = 'MANUAL-SSU-01,숭실대학교,"서울특별시 동작구 상도로 369, 숭실대학교 (상도동)",숭덕경상관 2층 입구,37.4964,126.9551,안내 자료,2026-12-01\n'


def _write(tmp_path, body):
    path = tmp_path / "aed_additions.csv"
    path.write_text(HEADER + body, encoding="utf-8")
    return path


def test_manual_records_are_tagged_and_pass_cleaning(tmp_path):
    records = clean.load_manual_records(_write(tmp_path, ROW))
    assert records[0]["data_source"] == "manual"
    assert records[0]["buildAddress"].startswith("서울특별시 동작구 상도로 369")

    cleaned, stats = clean.clean_records(records)
    assert stats["excluded_count"] == 0
    assert cleaned[0]["data_source"] == "manual"
    assert "some_operating_hours_missing" in cleaned[0]["quality_flags"]  # 운영시간 없음 → 정보 없음


def test_missing_manual_file_is_empty(tmp_path):
    assert clean.load_manual_records(tmp_path / "none.csv") == []


def test_manual_serial_must_have_prefix(tmp_path):
    with pytest.raises(ValueError, match="MANUAL-"):
        clean.load_manual_records(_write(tmp_path, ROW.replace("MANUAL-SSU-01", "069-1")))


def test_merge_manual_rejects_duplicate_serial():
    api = [{"serialSeq": "MANUAL-SSU-01"}]
    with pytest.raises(ValueError, match="겹칩니다"):
        clean.merge_manual(api, [{"serialSeq": "MANUAL-SSU-01"}])
    assert clean.merge_manual([{"serialSeq": "1"}], [{"serialSeq": "MANUAL-1"}])[-1]["serialSeq"] == "MANUAL-1"


def test_repository_manual_file_is_valid():
    records = clean.load_manual_records()
    cleaned, stats = clean.clean_records(records)
    assert stats["excluded_count"] == 0
    assert len({r["serialSeq"] for r in records}) == len(records)
