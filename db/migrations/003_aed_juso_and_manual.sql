-- 위치 보정 값 추가와 수동 추가 AED 구분 (02_refine_location, data/manual/)
-- init.sql로 새로 만든 DB에는 이미 있다. 기존 DB에만 한 번 실행한다 (여러 번 실행해도 안전).
--   docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' < db/migrations/003_aed_juso_and_manual.sql
-- 실행 뒤 파이프라인을 clean 단계부터 다시 돌린다: python pipeline/run_all.py --from clean

-- location_source에 juso_building(전자지도의 동·이름 건물), juso_address(전자지도의 주소 건물), manual_fix(직접 수정) 추가
ALTER TABLE aed DROP CONSTRAINT IF EXISTS aed_location_source_check;
ALTER TABLE aed ADD CONSTRAINT aed_location_source_check
    CHECK (location_source IN ('api', 'osm_building', 'juso_building', 'juso_address', 'manual_fix'));

-- 데이터 출처: api(공공데이터포털) / manual(기관 안내 자료로 추가, data/manual/aed_additions.csv)
ALTER TABLE aed ADD COLUMN IF NOT EXISTS data_source TEXT NOT NULL DEFAULT 'api';
ALTER TABLE aed DROP CONSTRAINT IF EXISTS aed_data_source_check;
ALTER TABLE aed ADD CONSTRAINT aed_data_source_check CHECK (data_source IN ('api', 'manual'));
