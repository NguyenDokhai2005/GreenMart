"""Lập lịch tự động chạy dự báo nhu cầu lúc 02:00 hằng đêm (Task #118, SRS 8.4).

Thiết kế:
- Thư viện: APScheduler (BackgroundScheduler).
- Thời gian: 02:00 giờ Asia/Ho_Chi_Minh mỗi đêm.
- Chống chạy trùng lặp:
  1. Kiểm tra forecast_run trong ngày (Asia/Ho_Chi_Minh) đã có lượt DONE hoặc RUNNING chưa.
  2. Tận dụng pg_advisory_xact_lock(1142026) trong start_forecast_run() chống race condition.
- Chạy bù khi lỡ giờ (Startup Catch-up Recovery):
  Nếu container khởi động trong khung 02:00 - 06:00 sáng mà hôm nay chưa có run nào, tự động chạy bù.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import logging
import os
import threading
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.db.connection import get_db_connection
from app.pipelines.daily_sales import InsufficientStockoutHistoryError
from app.pipelines.forecast_service import (
    ActiveRunConflictError,
    DEFAULT_MODEL_VERSION,
    EmptyDailySalesError,
    StaleDailySalesError,
    ensure_fresh_daily_sales,
    execute_background_forecast,
    start_forecast_run,
)

logger = logging.getLogger(__name__)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
CATCHUP_WINDOW_START_HOUR = 2  # 02:00
CATCHUP_WINDOW_END_HOUR = 6    # 06:00


def get_current_vn_time() -> datetime:
    """Lấy thời gian hiện tại theo múi giờ Asia/Ho_Chi_Minh."""
    return datetime.now(VN_TZ)


def has_run_executed_today(
    conn: Any,
    target_date: Optional[date] = None,
    min_hour: int = 2,
    expected_cutoff_date: Optional[date] = None,
) -> bool:
    """Kiểm tra xem ngày target_date (mặc định hôm nay theo giờ VN) đã có forecast_run hợp lệ chưa.

    Một lượt chạy được coi là hợp lệ nếu:
    - Trạng thái là DONE hoặc đang RUNNING.
    - Thời gian started_at (chuyển sang múi giờ Asia/Ho_Chi_Minh) cùng ngày và bắt đầu từ min_hour trở đi.
    - Nếu expected_cutoff_date được truyền vào: lượt DONE phải có target_date > expected_cutoff_date.
    """
    check_date = target_date or get_current_vn_time().date()
    sql = """
        SELECT id, status, started_at
        FROM forecast_run
        WHERE status IN ('DONE', 'RUNNING')
          AND (started_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date = %s
          AND EXTRACT(HOUR FROM (started_at AT TIME ZONE 'Asia/Ho_Chi_Minh')) >= %s
        ORDER BY id DESC
        LIMIT 1;
    """
    with conn.cursor() as cur:
        try:
            cur.execute(sql, (check_date, min_hour))
            row = cur.fetchone()
            if row:
                run_id = row[0]
                status = row[1]
                started_at = row[2]
                if expected_cutoff_date is not None and status == "DONE":
                    try:
                        cur.execute(
                            "SELECT MIN(target_date) FROM forecast_result WHERE run_id = %s;",
                            (run_id,),
                        )
                        min_row = cur.fetchone()
                        min_target = min_row[0] if min_row else None
                        if isinstance(min_target, datetime):
                            min_target = min_target.date()
                        elif isinstance(min_target, str):
                            try:
                                min_target = date.fromisoformat(min_target)
                            except ValueError:
                                min_target = None
                        if min_target is None or min_target <= expected_cutoff_date:
                            logger.info(
                                "Bản ghi forecast_run id=%d đã DONE nhưng MIN(target_date)=%s <= cutoff %s. Coi như chưa có run hợp lệ.",
                                run_id,
                                min_target,
                                expected_cutoff_date,
                            )
                            return False
                    except Exception as verify_exc:
                        logger.warning("Không thể đối soát MIN(target_date) cho run_id=%d: %s", run_id, verify_exc)

                logger.info(
                    "Đã tìm thấy forecast_run hợp lệ cho ngày %s: run_id=%d, status=%s, started_at=%s",
                    check_date,
                    run_id,
                    status,
                    started_at,
                )
                return True
        except Exception as exc:
            # Cho phép test trên SQLite mock fallback
            logger.warning("Truy vấn has_run_executed_today thất bại (DB dialect hoặc mock): %s", exc)
            return False

    return False


def run_nightly_forecast_job(
    connection_factory: Callable[[], Any] = get_db_connection,
    runner_fn: Callable[..., Any] = execute_background_forecast,
    now_dt: Optional[datetime] = None,
    run_etl: bool = True,
    etl_pipeline_fn: Optional[Callable[..., Any]] = None,
) -> Optional[int]:
    """Hàm thực thi công việc dự báo đêm theo lịch (02:00 Asia/Ho_Chi_Minh).

    Quy trình:
    1. Xác định ngày vận hành T và cutoff mục tiêu T - 1 (hết ngày hôm qua).
    2. Kiểm tra idempotency: Nếu hôm nay đã có run hoàn tất hoặc đang chạy, bỏ qua.
    3. Thực thi DailySalesPipeline nạp/cập nhật dữ liệu daily_sales tới hết ngày T - 1 (Issue #417).
    4. Kiểm tra độ mới (freshness check) và tạo forecast_run mới với advisory lock.
    5. Thực thi pipeline dự báo nền qua runner_fn(run_id).
    6. Trả về run_id nếu kích hoạt thành công, None nếu bị bỏ qua hoặc lỗi nghiệp vụ nhẹ.
    """
    current_time = now_dt or get_current_vn_time()
    today_vn = current_time.date()
    expected_cutoff = today_vn - timedelta(days=1)

    logger.info(
        "Bắt đầu job dự báo đêm lịch 02:00 (thời gian hệ thống VN: %s, cutoff mục tiêu: %s)",
        current_time.isoformat(),
        expected_cutoff,
    )

    try:
        with connection_factory() as conn:
            # 1. Kiểm tra xem hôm nay đã có run hợp lệ chưa
            if has_run_executed_today(conn, target_date=today_vn, min_hour=CATCHUP_WINDOW_START_HOUR):
                logger.info(
                    "Bỏ qua lịch 02:00: Hôm nay (%s) đã có lượt dự báo hoàn tất hoặc đang chạy.",
                    today_vn,
                )
                return None

            # 2. Chạy ETL nạp daily_sales tới T - 1 và kiểm tra độ mới (Issue #417)
            if run_etl:
                try:
                    ensure_fresh_daily_sales(
                        conn,
                        expected_cutoff_date=expected_cutoff,
                        pipeline_fn=etl_pipeline_fn,
                    )
                except (EmptyDailySalesError, StaleDailySalesError, InsufficientStockoutHistoryError) as etl_err:
                    logger.error("Chặn job dự báo đêm do ETL lỗi hoặc thiếu lịch sử stockout: %s", etl_err)
                    return None
                except Exception as etl_exc:
                    logger.exception("Lỗi khi thực thi ETL trong job dự báo đêm: %s", etl_exc)
                    return None

            # 3. Tạo bản ghi forecast_run mới (có advisory lock)
            run_id, started_at = start_forecast_run(
                conn,
                model_version=DEFAULT_MODEL_VERSION,
                expected_cutoff_date=expected_cutoff,
            )
            logger.info("Đã tạo forecast_run thành công cho lịch đêm: run_id=%d, started_at=%s", run_id, started_at)

    except ActiveRunConflictError as err:
        logger.info("Bỏ qua lịch 02:00 do xung đột với run đang chạy khác: %s", err)
        return None
    except EmptyDailySalesError as err:
        logger.warning("Bỏ qua lịch 02:00 do bảng daily_sales trống: %s", err)
        return None
    except StaleDailySalesError as err:
        logger.warning("Bỏ qua lịch 02:00 do dữ liệu daily_sales bị cũ: %s", err)
        return None
    except Exception as exc:
        logger.exception("Lỗi bất ngờ khi khởi tạo forecast_run cho lịch đêm: %s", exc)
        return None

    # 4. Thực thi pipeline dự báo nền
    try:
        runner_fn(run_id=run_id, expected_cutoff_date=expected_cutoff)
        logger.info("Hoàn tất thực thi pipeline dự báo đêm cho run_id=%d", run_id)
        return run_id
    except Exception as exc:
        logger.exception("Lỗi khi thực thi pipeline dự báo đêm cho run_id=%d: %s", run_id, exc)
        return run_id


def check_and_run_missed_forecast(
    connection_factory: Callable[[], Any] = get_db_connection,
    runner_fn: Callable[..., Any] = execute_background_forecast,
    now_dt: Optional[datetime] = None,
    scheduler: Optional[BackgroundScheduler] = None,
) -> Optional[Any]:
    """Kiểm tra và chạy bù dự báo nếu bị lỡ lịch 02:00 khi khởi động container (Issue #417).

    Khởi động container sau 02:00 sáng mà hôm nay chưa có lượt chạy dự báo hợp lệ sẽ kích hoạt chạy bù.
    Không giới hạn cứng trong khung 02:00 - 06:00 (đáp ứng tiêu chí Issue #417).
    Chạy bù được đẩy vào nền (qua APScheduler hoặc daemon thread) để không chặn tiến trình
    khởi động FastAPI (lifespan) và không gây timeout cho các probe /healthz, /livez.
    """
    current_time = now_dt or get_current_vn_time()
    current_hour = current_time.hour
    today_vn = current_time.date()

    if current_hour < CATCHUP_WINDOW_START_HOUR:
        logger.info(
            "Khởi động lúc %02d:%02d: Trước giờ chạy định kỳ (%02d:00), chờ cron định kỳ kích hoạt.",
            current_hour,
            current_time.minute,
            CATCHUP_WINDOW_START_HOUR,
        )
        return None

    logger.info(
        "Kiểm tra lỡ lịch chạy 02:00 lúc khởi động (hiện tại: %02d:%02d ngày %s)...",
        current_hour,
        current_time.minute,
        today_vn,
    )

    expected_cutoff = today_vn - timedelta(days=1)
    try:
        with connection_factory() as conn:
            if has_run_executed_today(
                conn,
                target_date=today_vn,
                min_hour=CATCHUP_WINDOW_START_HOUR,
                expected_cutoff_date=expected_cutoff,
            ):
                logger.info("Hôm nay (%s) đã có lượt chạy dự báo hợp lệ (cutoff >= %s), không cần chạy bù.", today_vn, expected_cutoff)
                return None
    except Exception as exc:
        logger.warning("Không thể kiểm tra trạng thái lượt chạy khi khởi động: %s", exc)
        return None

    logger.warning(
        "Phát hiện lỡ lịch chạy dự báo 02:00 ngày %s (thời gian khởi động: %s). "
        "Tiến hành kích hoạt chạy bù nền (Startup Catch-up Recovery)...",
        today_vn,
        current_time.isoformat(),
    )

    if scheduler is not None:
        job = scheduler.add_job(
            run_nightly_forecast_job,
            trigger="date",
            run_date=current_time,
            id="catchup_forecast",
            name="Startup catch-up demand forecast run",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            kwargs={
                "connection_factory": connection_factory,
                "runner_fn": runner_fn,
                "now_dt": current_time,
            },
        )
        logger.info("Đã đưa job chạy bù vào hàng đợi nền của APScheduler: id=catchup_forecast")
        return job

    # Fallback khi scheduler không được truyền vào: chạy trong daemon thread để không chặn
    thread = threading.Thread(
        target=run_nightly_forecast_job,
        kwargs={
            "connection_factory": connection_factory,
            "runner_fn": runner_fn,
            "now_dt": current_time,
        },
        name="catchup_forecast_thread",
        daemon=True,
    )
    thread.start()
    logger.info("Đã khởi chạy bù trong daemon thread.")
    return thread


def create_and_start_scheduler(
    connection_factory: Callable[[], Any] = get_db_connection,
    runner_fn: Callable[..., Any] = execute_background_forecast,
) -> Optional[BackgroundScheduler]:
    """Khởi tạo và kích hoạt APScheduler chạy ngầm lúc 02:00 Asia/Ho_Chi_Minh."""
    enabled_str = os.environ.get("FORECAST_SCHEDULER_ENABLED", "true").strip().lower()
    if enabled_str not in ("1", "true", "yes", "on"):
        logger.info("FORECAST_SCHEDULER_ENABLED=false: Scheduler định kỳ đã tắt.")
        return None

    scheduler = BackgroundScheduler(timezone=VN_TZ)

    # Thêm cron job chạy lúc 02:00 hằng ngày
    trigger = CronTrigger(
        hour=2,
        minute=0,
        timezone=VN_TZ,
    )

    def scheduled_wrapper():
        run_nightly_forecast_job(
            connection_factory=connection_factory,
            runner_fn=runner_fn,
        )

    scheduler.add_job(
        scheduled_wrapper,
        trigger=trigger,
        id="nightly_forecast_0200",
        name="Nightly demand forecast at 02:00 Asia/Ho_Chi_Minh",
        replace_existing=True,
        misfire_grace_time=3600,  # Cho phép kích hoạt trễ tối đa 1 giờ nếu scheduler bị lag
        coalesce=True,            # Gộp nhiều lần kích hoạt trễ thành 1 lần duy nhất
        max_instances=1,          # Đảm bảo chỉ 1 thread chạy job tại 1 thời điểm
    )

    scheduler.start()
    logger.info("APScheduler đã được khởi động thành công với lịch 02:00 hằng đêm (Asia/Ho_Chi_Minh).")
    return scheduler
