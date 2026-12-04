"""Unit tests cho logic suy stockout từ sổ kho DB, nhận diện thiếu lịch sử & provenance (#432)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pandas as pd
import pytest

from app.api.router import create_forecast_router, register_auth_exception_handler
from app.api.schemas import ForecastMetricsBreakdown, ForecastRunDetailResponse
from app.models.evaluator import (
    build_metrics_breakdown_payload,
    build_standardized_evaluation_summary,
    evaluate_lightgbm_pipeline,
    format_full_comparison_report,
)
from app.pipelines.daily_sales import (
    DailySalesPipeline,
    InsufficientStockoutHistoryError,
    InventoryTransactionStockoutProvider,
    STOCKOUT_DEF_LEGACY,
    STOCKOUT_SOURCE_DB,
    STOCKOUT_SOURCE_JSON,
    STOCKOUT_SOURCE_LEGACY,
    STOCKOUT_STATUS_FULL_DAY,
    STOCKOUT_STATUS_NONE,
    STOCKOUT_STATUS_PARTIAL_DAY,
    STOCKOUT_STATUS_UNKNOWN,
    assess_daily_sales_stockout_quality,
    build_daily_sales,
    compute_daily_stockout_from_ledger,
    parse_args,
)
from app.pipelines.forecast_service import (
    ensure_fresh_daily_sales,
    get_forecast_run_detail,
    verify_daily_sales_stockout_history,
)

TIMEZONE_VN = ZoneInfo("Asia/Ho_Chi_Minh")


def _sample_catalog():
    df_branches = pd.DataFrame([
        {"id": 1, "code": "GM-001", "is_active": True},
        {"id": 2, "code": "GM-002", "is_active": True},
    ])
    df_products = pd.DataFrame([
        {"id": 101, "sku": "SKU-101", "sale_price": 50000, "is_active": True},
        {"id": 102, "sku": "SKU-102", "sale_price": 30000, "is_active": True},
    ])
    return df_branches, df_products


def _empty_sales_inputs():
    df_branches, df_products = _sample_catalog()
    return {
        "df_orders": pd.DataFrame(columns=["id", "branch_id", "status", "completed_at", "subtotal", "discount", "total"]),
        "df_order_items": pd.DataFrame(columns=["id", "order_id", "product_id", "quantity", "unit_price", "discount", "line_total"]),
        "df_returns": pd.DataFrame(columns=["id", "order_id", "branch_id", "status", "approved_at", "refund_amount"]),
        "df_return_items": pd.DataFrame(columns=["id", "return_id", "order_item_id", "quantity", "condition"]),
        "df_promotions": pd.DataFrame(columns=["id", "code", "type", "level", "value", "start_at", "end_at", "status"]),
        "df_promo_branches": pd.DataFrame(columns=["promotion_id", "branch_id"]),
        "df_promo_products": pd.DataFrame(columns=["promotion_id", "product_id"]),
        "df_branches": df_branches,
        "df_products": df_products,
    }


def test_ledger_full_day_partial_day_and_carry_forward():
    """Fixture kiểm tra đủ: full-day, partial-day (kể cả chạm 0 rồi nhập bù), không giao dịch và carry-forward."""
    df_opening = pd.DataFrame([
        # (1, 101): mở kỳ với available = 5 (on_hand=5, reserved=0)
        {"id": 1, "branch_id": 1, "product_id": 101, "on_hand_after": 5, "reserved_after": 0, "created_at": datetime(2026, 10, 31, 20, 0, tzinfo=TIMEZONE_VN)},
        # (1, 102): mở kỳ với available = 0 (on_hand=2, reserved=2 => khả dụng 0!)
        {"id": 2, "branch_id": 1, "product_id": 102, "on_hand_after": 2, "reserved_after": 2, "created_at": datetime(2026, 10, 31, 21, 0, tzinfo=TIMEZONE_VN)},
    ])
    df_tx = pd.DataFrame([
        # (1, 101): 02/11 bán hết về 0 lúc 11:00 -> PARTIAL_DAY; 03/11 không tx -> carry-forward FULL_DAY;
        #           04/11 nhập lại lúc 09:00 -> PARTIAL_DAY; 05/11 không tx -> carry-forward NONE
        {"id": 10, "branch_id": 1, "product_id": 101, "on_hand_after": 0, "reserved_after": 0, "created_at": datetime(2026, 11, 2, 11, 0, tzinfo=TIMEZONE_VN)},
        {"id": 11, "branch_id": 1, "product_id": 101, "on_hand_after": 20, "reserved_after": 0, "created_at": datetime(2026, 11, 4, 9, 0, tzinfo=TIMEZONE_VN)},
        # (1, 102): 02/11 vẫn available=0 dù có RESERVE/RELEASE ở mức 0 -> FULL_DAY;
        #           03/11 nhập 5 lúc 10:00 rồi bán hết lúc 10:05 -> PARTIAL_DAY; 04/11..05/11 carry-forward FULL_DAY
        {"id": 20, "branch_id": 1, "product_id": 102, "on_hand_after": 2, "reserved_after": 2, "created_at": datetime(2026, 11, 2, 14, 0, tzinfo=TIMEZONE_VN)},
        {"id": 21, "branch_id": 1, "product_id": 102, "on_hand_after": 7, "reserved_after": 2, "created_at": datetime(2026, 11, 3, 10, 0, tzinfo=TIMEZONE_VN)},
        {"id": 22, "branch_id": 1, "product_id": 102, "on_hand_after": 2, "reserved_after": 2, "created_at": datetime(2026, 11, 3, 10, 5, tzinfo=TIMEZONE_VN)},
        # (2, 101): mở kỳ ở mức 10 tại 01/11 08:00 (thiếu opening đầu ngày 01/11 -> UNKNOWN / None),
        #           nhưng 02/11 chạm 0 lúc 10:00 rồi nhập bù lúc 10:30 -> PARTIAL_DAY (False), 03/11 -> NONE
        {"id": 30, "branch_id": 2, "product_id": 101, "on_hand_after": 10, "reserved_after": 0, "created_at": datetime(2026, 11, 1, 8, 0, tzinfo=TIMEZONE_VN)},
        {"id": 31, "branch_id": 2, "product_id": 101, "on_hand_after": 0, "reserved_after": 0, "created_at": datetime(2026, 11, 2, 10, 0, tzinfo=TIMEZONE_VN)},
        {"id": 32, "branch_id": 2, "product_id": 101, "on_hand_after": 8, "reserved_after": 0, "created_at": datetime(2026, 11, 2, 10, 30, tzinfo=TIMEZONE_VN)},
    ])

    df_status = compute_daily_stockout_from_ledger(
        branch_ids=[1, 2],
        product_ids=[101, 102],
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 5),
        df_opening=df_opening,
        df_transactions=df_tx,
    )

    got = {
        (r.sale_date, r.branch_id, r.product_id): (r.stockout_status, r.stockout)
        for r in df_status.itertuples(index=False)
    }

    assert got[(date(2026, 11, 1), 1, 101)] == (STOCKOUT_STATUS_NONE, False)
    assert got[(date(2026, 11, 2), 1, 101)] == (STOCKOUT_STATUS_PARTIAL_DAY, False)
    assert got[(date(2026, 11, 3), 1, 101)] == (STOCKOUT_STATUS_FULL_DAY, True)
    assert got[(date(2026, 11, 4), 1, 101)] == (STOCKOUT_STATUS_PARTIAL_DAY, False)
    assert got[(date(2026, 11, 5), 1, 101)] == (STOCKOUT_STATUS_NONE, False)

    assert got[(date(2026, 11, 1), 1, 102)] == (STOCKOUT_STATUS_FULL_DAY, True)
    assert got[(date(2026, 11, 2), 1, 102)] == (STOCKOUT_STATUS_FULL_DAY, True)
    assert got[(date(2026, 11, 3), 1, 102)] == (STOCKOUT_STATUS_PARTIAL_DAY, False)
    assert got[(date(2026, 11, 4), 1, 102)] == (STOCKOUT_STATUS_FULL_DAY, True)
    assert got[(date(2026, 11, 5), 1, 102)] == (STOCKOUT_STATUS_FULL_DAY, True)

    assert got[(date(2026, 11, 1), 2, 101)] == (STOCKOUT_STATUS_UNKNOWN, None)
    assert got[(date(2026, 11, 2), 2, 101)] == (STOCKOUT_STATUS_PARTIAL_DAY, False)
    assert got[(date(2026, 11, 3), 2, 101)] == (STOCKOUT_STATUS_NONE, False)


def test_ledger_exact_vn_midnight_applied_once_and_id_tiebreak():
    """Giao dịch đúng 00:00:00+07 áp dụng đúng 1 lần (kể cả khi có bản ghi cũ hơn ở df_opening) & tie-break theo id."""
    # Giao dịch cũ trước start_date là available=10; đúng 2026-08-01 00:00:00+07 (2026-07-31 17:00 UTC) về 0
    df_opening = pd.DataFrame([
        {"id": 1, "branch_id": 1, "product_id": 101, "available_after": 10, "created_at": datetime(2026, 7, 31, 10, 0, tzinfo=TIMEZONE_VN)},
    ])
    df_tx = pd.DataFrame([
        # Đúng 00:00:00+07 ngày start_date (2026-08-01) -> cập nhật opening thành 0 (không phải PARTIAL_DAY!)
        {"id": 2, "branch_id": 1, "product_id": 101, "available_after": 0, "created_at": datetime(2026, 7, 31, 17, 0, 0, tzinfo=timezone.utc)},
        # Đúng 00:00:00+07 ngày 2026-08-02 -> id=3 về 0 nhưng id=4 cùng giây nâng lên 5 -> 02/08 là NONE
        {"id": 3, "branch_id": 1, "product_id": 101, "available_after": 0, "created_at": datetime(2026, 8, 1, 17, 0, 0, tzinfo=timezone.utc)},
        {"id": 4, "branch_id": 1, "product_id": 101, "available_after": 5, "created_at": datetime(2026, 8, 1, 17, 0, 0, tzinfo=timezone.utc)},
        # Đúng 00:00:00+07 ngày 2026-08-03 -> hạ về 0 -> 03/08 là FULL_DAY
        {"id": 5, "branch_id": 1, "product_id": 101, "available_after": 0, "created_at": datetime(2026, 8, 2, 17, 0, 0, tzinfo=timezone.utc)},
    ])

    df_status = compute_daily_stockout_from_ledger(
        branch_ids=[1],
        product_ids=[101],
        start_date=date(2026, 8, 1),
        end_date=date(2026, 8, 3),
        df_opening=df_opening,
        df_transactions=df_tx,
    )

    got = {r.sale_date: (r.stockout_status, r.stockout) for r in df_status.itertuples(index=False)}
    assert got[date(2026, 8, 1)] == (STOCKOUT_STATUS_FULL_DAY, True)
    assert got[date(2026, 8, 2)] == (STOCKOUT_STATUS_NONE, False)
    assert got[date(2026, 8, 3)] == (STOCKOUT_STATUS_FULL_DAY, True)


def test_seed_style_missing_history_sets_nullable_unknown_not_false():
    """Mô phỏng dữ liệu seed: thiếu lịch sử cả kỳ -> UNKNOWN và stockout=NULL (<NA>), không gán False."""
    inputs = _empty_sales_inputs()
    df_tx_seed = pd.DataFrame([
        {"id": 1, "branch_id": 1, "product_id": 101, "on_hand_after": 35, "reserved_after": 0, "created_at": datetime(2026, 10, 31, 23, 45, tzinfo=TIMEZONE_VN)},
    ])
    ledger_payload = {
        "kind": "ledger_raw",
        "source": STOCKOUT_SOURCE_DB,
        "df_opening": pd.DataFrame(columns=["id", "branch_id", "product_id", "available_after", "created_at"]),
        "df_transactions": df_tx_seed,
    }

    df_daily = build_daily_sales(
        **inputs,
        stockout_schedule_data=ledger_payload,
        start_date=date(2026, 10, 29),
        end_date=date(2026, 10, 31),
        stockout_source=STOCKOUT_SOURCE_DB,
    )

    assert len(df_daily) == 12
    assert (df_daily["stockout_status"] == STOCKOUT_STATUS_UNKNOWN).all()
    assert df_daily["stockout"].isna().all()
    assert (df_daily["stockout_source"] == STOCKOUT_SOURCE_DB).all()

    quality = assess_daily_sales_stockout_quality(df_daily)
    assert quality["data_quality_status"] == "MISSING_HISTORY"
    assert quality["unknown_count"] == 12
    assert quality["coverage_ratio"] == 0.0
    assert quality["warnings"]


def test_legacy_false_data_never_inferred_as_none_or_complete():
    """Dữ liệu legacy thiếu metadata: stockout=False cũ giữ dấu LEGACY_UNVERIFIED, không suy ra NONE hay COMPLETE."""
    df_legacy = pd.DataFrame([
        {"sale_date": date(2026, 10, 1), "branch_id": 1, "product_id": 101, "qty_net": 5, "stockout": False},
        {"sale_date": date(2026, 10, 2), "branch_id": 1, "product_id": 101, "qty_net": 0, "stockout": False},
    ])
    q_legacy = assess_daily_sales_stockout_quality(df_legacy)
    assert q_legacy["stockout_source"] == STOCKOUT_SOURCE_LEGACY
    assert q_legacy["stockout_definition"] == STOCKOUT_DEF_LEGACY
    assert q_legacy["data_quality_status"] == "LEGACY_UNVERIFIED"
    assert q_legacy["in_stock_count"] == 0
    assert q_legacy["unknown_count"] == 2
    assert q_legacy["coverage_ratio"] == 0.0
    assert q_legacy["warnings"]

    # Kiểm tra get_forecast_run_detail cho lượt chạy cũ thiếu provenance trong metrics_breakdown
    now = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_cur.fetchone.return_value = (12, "DONE", now, now, "LightGBM-Legacy", 0.5, 0.4, 0.6, 0.5)

    detail = get_forecast_run_detail(mock_conn, 12)
    assert detail is not None
    assert detail["legacy"] is True
    assert detail["stockout_source"] == STOCKOUT_SOURCE_LEGACY
    assert detail["stockout_data_quality_status"] == "LEGACY_UNVERIFIED"
    assert detail["stockout_coverage_ratio"] is None

    dto = ForecastRunDetailResponse.model_validate(detail)
    dumped = dto.model_dump(by_alias=True, mode="json")
    assert dumped["stockoutDataQualityStatus"] == "LEGACY_UNVERIFIED"


def test_pipeline_db_source_blocks_missing_history_and_allows_warn_policy(monkeypatch):
    """Pipeline DB mặc định block khi thiếu lịch sử; warn vẫn ghi kèm cảnh báo; dry-run trả chẩn đoán."""
    inputs = _empty_sales_inputs()
    mock_conn = MagicMock()
    pipeline = DailySalesPipeline(stockout_source="db", stockout_policy="block")
    monkeypatch.setattr(pipeline, "fetch_raw_data_from_db", lambda conn, s, e: inputs)
    load_mock = MagicMock()
    monkeypatch.setattr(pipeline, "load_dataframe_to_db", load_mock)
    monkeypatch.setattr(
        InventoryTransactionStockoutProvider,
        "load_ledger_daily_statuses",
        staticmethod(
            lambda conn, s, e: {
                "kind": "ledger_raw",
                "source": STOCKOUT_SOURCE_DB,
                "df_opening": pd.DataFrame(columns=["id", "branch_id", "product_id", "available_after", "created_at"]),
                "df_transactions": pd.DataFrame(columns=["id", "branch_id", "product_id", "available_after", "created_at"]),
            }
        ),
    )

    with pytest.raises(InsufficientStockoutHistoryError) as exc_info:
        pipeline.run(date(2026, 11, 1), date(2026, 11, 3), dry_run=False, conn=mock_conn)
    load_mock.assert_not_called()
    assert exc_info.value.quality_summary["data_quality_status"] == "MISSING_HISTORY"
    assert exc_info.value.quality_summary["unknown_count"] == 12

    dry_stats = pipeline.run(date(2026, 11, 1), date(2026, 11, 3), dry_run=True, conn=mock_conn)
    assert dry_stats["status"] == "DRY_RUN_WITH_WARNINGS"
    assert dry_stats["stockout_data_quality_status"] == "MISSING_HISTORY"
    assert dry_stats["stockout_unknown_count"] == 12
    assert dry_stats["stockout_coverage_ratio"] == 0.0

    warn_stats = pipeline.run(
        date(2026, 11, 1),
        date(2026, 11, 3),
        dry_run=False,
        conn=mock_conn,
        stockout_policy="warn",
    )
    load_mock.assert_called_once()
    assert warn_stats["status"] == "LOADED_WITH_WARNINGS"
    assert warn_stats["data_quality_warnings"]


def test_json_benchmark_provenance_and_mixed_source_detection():
    """Nguồn JSON giữ nguyên nhãn benchmark #109 và gắn provenance JSON_BENCHMARK; phát hiện trộn nguồn."""
    inputs = _empty_sales_inputs()
    json_schedule = [
        {"date": "2026-10-01", "branch_id": 1, "product_id": 101, "mode": "MID_DAY"},
        {"date": "2026-10-02", "branch_id": 1, "product_id": 101, "mode": "FULL_DAY"},
    ]
    df_json = build_daily_sales(
        **inputs,
        stockout_schedule_data=json_schedule,
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 2),
    )

    q_json = assess_daily_sales_stockout_quality(df_json)
    assert q_json["stockout_source"] == STOCKOUT_SOURCE_JSON
    assert q_json["data_quality_status"] == "COMPLETE"
    assert q_json["full_day_count"] == 1
    assert q_json["partial_day_count"] == 1
    assert q_json["unknown_count"] == 0
    assert q_json["coverage_ratio"] == 1.0

    df_mixed = df_json.copy()
    df_mixed.loc[0, "stockout_source"] = STOCKOUT_SOURCE_DB
    q_mixed = assess_daily_sales_stockout_quality(df_mixed)
    assert q_mixed["stockout_source"] == "MIXED"
    assert q_mixed["data_quality_status"] == "MIXED_SOURCE"
    assert q_mixed["warnings"]

    with pytest.raises(InsufficientStockoutHistoryError):
        evaluate_lightgbm_pipeline(df_daily=df_mixed, stockout_policy="block")


def test_evaluator_reports_eval_window_denominator_and_provenance():
    """Mẫu số tỷ lệ bao phủ đúng bằng (ngày x SKU x chi nhánh) thuộc phạm vi đánh giá; báo cáo ghi đủ metadata."""
    start = date(2026, 8, 1)
    records = []
    for offset in range(65):
        d = start + timedelta(days=offset)
        for b_id in (1, 2):
            for p_id in (101, 102):
                qty = float(5 + (offset % 3)) if p_id == 101 else (1.0 if offset % 4 == 0 else 0.0)
                is_partial = (offset == 10 and b_id == 1 and p_id == 101)
                is_full = (offset == 40 and b_id == 1 and p_id == 101)
                records.append({
                    "sale_date": d,
                    "branch_id": b_id,
                    "product_id": p_id,
                    "qty_sold": int(qty),
                    "qty_returned": 0,
                    "qty_net": qty,
                    "revenue": qty * 10000.0,
                    "promo_flag": False,
                    "promo_discount_pct": 0.0,
                    "stockout": is_full,
                    "stockout_status": (
                        STOCKOUT_STATUS_FULL_DAY if is_full
                        else (STOCKOUT_STATUS_PARTIAL_DAY if is_partial else STOCKOUT_STATUS_NONE)
                    ),
                    "stockout_source": STOCKOUT_SOURCE_DB,
                })
    df_db = pd.DataFrame(records)

    report, _ = evaluate_lightgbm_pipeline(
        df_daily=df_db,
        horizons=(7, 30),
        objectives=("regression_l1", "tweedie"),
        sample_step_days=7,
        fixed_slow_thresholds={7: 0.4, 30: 0.4},
        stockout_policy="block",
    )
    # 30 ngày đánh giá x 2 CN x 2 SP = 120 ô đánh giá
    assert report.stockout_provenance["total_evaluation_cells"] == 120
    assert report.stockout_provenance["stockout_source"] == STOCKOUT_SOURCE_DB
    assert report.stockout_provenance["data_quality_status"] == "COMPLETE"
    assert report.stockout_provenance["coverage_ratio"] == 1.0

    md = format_full_comparison_report(report)
    assert "DB_LEDGER" in md
    assert "FULL_DAY_VN_LEDGER" in md
    assert "120" in md

    summary = build_standardized_evaluation_summary(report)
    assert summary["stockout_provenance"]["total_evaluation_cells"] == 120

    breakdown = build_metrics_breakdown_payload(report)
    parsed = ForecastMetricsBreakdown.model_validate(breakdown)
    assert parsed.stockout_provenance is not None
    assert parsed.stockout_provenance.total_evaluation_cells == 120
    assert parsed.stockout_provenance.stockout_coverage_ratio == 1.0

    # Đưa 3 ô UNKNOWN (stockout=pd.NA) vào cửa sổ đánh giá 30 ngày (cutoff + 1..3) -> 117/120 = 0.975
    df_partial = df_db.copy()
    df_partial["stockout"] = df_partial["stockout"].astype("boolean")
    mask_3_eval_cells = (df_partial["sale_date"] >= report.test_start_date) & (df_partial["sale_date"] <= report.test_start_date + timedelta(days=2)) & (df_partial["branch_id"] == 1) & (df_partial["product_id"] == 101)
    df_partial.loc[mask_3_eval_cells, "stockout_status"] = STOCKOUT_STATUS_UNKNOWN
    df_partial.loc[mask_3_eval_cells, "stockout"] = pd.NA

    with pytest.raises(InsufficientStockoutHistoryError):
        evaluate_lightgbm_pipeline(df_daily=df_partial, stockout_policy="block")

    report_warn, _ = evaluate_lightgbm_pipeline(
        df_daily=df_partial,
        horizons=(7, 30),
        objectives=("regression_l1", "tweedie"),
        sample_step_days=7,
        fixed_slow_thresholds={7: 0.4, 30: 0.4},
        stockout_policy="warn",
    )
    assert report_warn.stockout_provenance["data_quality_status"] == "PARTIAL_HISTORY"
    assert report_warn.stockout_provenance["unknown_count"] == 3
    assert report_warn.stockout_provenance["total_evaluation_cells"] == 120
    assert report_warn.stockout_provenance["coverage_ratio"] == pytest.approx(117 / 120, abs=1e-6)
    assert report_warn.stockout_provenance["stockout_policy"] == "warn"


def test_post_forecast_run_returns_409_insufficient_stockout_history(auth_headers, monkeypatch):
    """POST /forecast/run trả HTTP 409 với code INSUFFICIENT_STOCKOUT_HISTORY khi bị chặn do thiếu lịch sử."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    @contextmanager
    def mock_conn_factory():
        yield mock_conn

    app = FastAPI()
    register_auth_exception_handler(app)
    router = create_forecast_router(
        connection_factory=mock_conn_factory,
        background_runner=MagicMock(),
        etl_pipeline_fn=MagicMock(side_effect=InsufficientStockoutHistoryError("Thiếu lịch sử tồn kho trong DB")),
    )
    app.include_router(router)
    client = TestClient(app)

    # Giả lập daily_sales chưa đạt cutoff để ensure_fresh_daily_sales chạy etl_pipeline_fn
    mock_cur.fetchone.return_value = (date(2025, 11, 1), date(2026, 1, 1))
    res = client.post("/forecast/run", headers=auth_headers)
    assert res.status_code == 409
    assert res.json()["code"] == "INSUFFICIENT_STOCKOUT_HISTORY"

    # Trường hợp 2: daily_sales đã có sẵn cột mở rộng và verify_daily_sales_stockout_history chặn lại
    app2 = FastAPI()
    register_auth_exception_handler(app2)
    router2 = create_forecast_router(
        connection_factory=mock_conn_factory,
        background_runner=MagicMock(),
        etl_pipeline_fn=MagicMock(return_value={"total_rows": 100}),
    )
    app2.include_router(router2)
    client2 = TestClient(app2)
    monkeypatch.setattr(
        "app.api.router.ensure_fresh_daily_sales",
        lambda *args, **kwargs: {"status": "ALREADY_FRESH", "cutoff_date": date(2026, 11, 1)},
    )
    monkeypatch.setattr(
        "app.pipelines.forecast_service.get_daily_sales_schema_capabilities",
        lambda conn: {"has_stockout_status": True, "has_stockout_source": True, "stockout_nullable": True},
    )
    mock_cur.fetchone.return_value = (1000, 1000, 1)  # 1000 UNKNOWN / 1000 rows
    res2 = client2.post("/forecast/run", headers=auth_headers)
    assert res2.status_code == 409
    assert res2.json()["code"] == "INSUFFICIENT_STOCKOUT_HISTORY"


def test_cli_parse_args_and_ensure_fresh_stockout_env(monkeypatch):
    """Kiểm tra CLI --stockout-policy và env FORECAST_STOCKOUT_SOURCE/FORECAST_STOCKOUT_HISTORY_POLICY."""
    args = parse_args(["--historical-seed", "--stockout-source", "db", "--stockout-policy", "warn"])
    assert args.stockout_source == "db"
    assert args.stockout_policy == "warn"

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_cur.fetchone.side_effect = [
        (date(2025, 11, 1), date(2026, 11, 20)),
        (date(2025, 11, 1), date(2026, 11, 22)),
    ]

    captured = {}

    class FakePipeline:
        def __init__(self, allow_missing_stockout, stockout_source, stockout_policy):
            captured["allow_missing_stockout"] = allow_missing_stockout
            captured["stockout_source"] = stockout_source
            captured["stockout_policy"] = stockout_policy

        def run(self, start_date, end_date, conn=None):
            return {"total_rows": 10}

    monkeypatch.setenv("FORECAST_STOCKOUT_SOURCE", "json")
    monkeypatch.setenv("FORECAST_STOCKOUT_HISTORY_POLICY", "warn")
    monkeypatch.setattr("app.pipelines.daily_sales.DailySalesPipeline", FakePipeline)
    monkeypatch.setattr("app.pipelines.daily_sales.resolve_operational_date_range", lambda now_dt=None, conn=None: (date(2026, 11, 15), date(2026, 11, 22)))

    res = ensure_fresh_daily_sales(mock_conn, expected_cutoff_date=date(2026, 11, 22))
    assert res["status"] == "ETL_LOADED"
    assert captured == {
        "allow_missing_stockout": False,
        "stockout_source": "json",
        "stockout_policy": "warn",
    }
