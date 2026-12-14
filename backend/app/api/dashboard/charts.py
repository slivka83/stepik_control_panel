"""Monthly chart series: revenue, submissions, active students, certificates."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import extract, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_user
from app.api.dashboard.common import (
    format_month_label,
    get_courses_for_user,
    in_clause,
    weighted_success_pct,
    wilson_success_pct,
)
from app.api.dashboard.course_filter import (
    filter_financials,
    parse_course_ids,
    published_solutions_stats,
)
from app.database import get_db
from app.models import FinancialSnapshot, Submission, User

router = APIRouter()


@router.get("/revenue")
async def get_revenue(
    user: User = Depends(get_user),
    db: AsyncSession = Depends(get_db),
    course_ids: str = Query(None),
):
    parsed = parse_course_ids(course_ids)
    snapshot_result = await db.execute(select(FinancialSnapshot).limit(1))
    snapshot = snapshot_result.scalar_one_or_none()
    if not snapshot:
        return {"months": []}
    snapshot_data = snapshot.data if isinstance(snapshot.data, dict) else {}
    if parsed is None:
        months = snapshot_data.get("months", [])
        if not isinstance(months, list):
            months = []
        months = [m for m in months if isinstance(m, dict)]
    else:
        courses, _ = await get_courses_for_user(db, user, parsed)
        selected_stepik_ids = {c.stepik_course_id for c in courses}
        months = filter_financials(snapshot_data, selected_stepik_ids)["months"]
    return {"months": months}


@router.get("/submissions")
async def get_submissions(
    user: User = Depends(get_user),
    db: AsyncSession = Depends(get_db),
    course_ids: str = Query(None),
):
    courses, selected_course_ids = await get_courses_for_user(db, user, parse_course_ids(course_ids))

    if not selected_course_ids:
        return {"months": [], "by_course": [], "years": [], "published_total": 0}

    selected_stepik_ids = {c.stepik_course_id for c in courses}
    published_monthly, published_yearly, published_per_course = await published_solutions_stats(db, selected_stepik_ids)

    month_result = await db.execute(
        select(
            extract("year", Submission.submission_time).label("year"),
            extract("month", Submission.submission_time).label("month"),
            func.count(Submission.id).label("total"),
            func.count(Submission.id).filter(Submission.status == "correct").label("correct"),
            func.count(func.distinct(Submission.user_id)).label("students"),
        )
        .where(Submission.course_id.in_(selected_course_ids), Submission.is_author.is_(False))
        .group_by("year", "month")
        .order_by("year", "month")
    )
    month_rows = month_result.all()

    # Средний успех по строкам (не по попыткам): unweighted mean, иначе
    # один доминирующий месяц/курс сдвигает global в свою сторону.
    rates = [row.correct / row.total for row in month_rows if row.total > 0]
    global_pct = (sum(rates) / len(rates) * 100) if rates else 0.0

    months = []
    for row in month_rows:
        y, m = int(row.year), int(row.month)
        months.append(
            {
                "month": format_month_label(m, y),
                "year": y,
                "month_num": m,
                "total": row.total,
                "correct": row.correct,
                "students": row.students,
                "published": published_monthly.get((y, m), 0),
                "success_pct": round(wilson_success_pct(row.correct, row.total), 1),
                "weighted_success_pct": round(weighted_success_pct(row.correct, row.total, global_pct), 1),
            }
        )

    year_stats: dict[int, dict[str, int]] = {}
    for row in month_rows:
        y = int(row.year)
        agg = year_stats.setdefault(y, {"year": y, "total": 0, "correct": 0})
        agg["total"] += row.total
        agg["correct"] += row.correct

    year_students_result = await db.execute(
        select(
            extract("year", Submission.submission_time).label("year"),
            func.count(func.distinct(Submission.user_id)).label("students"),
        )
        .where(Submission.course_id.in_(selected_course_ids), Submission.is_author.is_(False))
        .group_by("year")
    )
    for year_row in year_students_result.all():
        y = int(year_row.year)
        if y in year_stats:
            year_stats[y]["students"] = year_row.students
    years = []
    for y in sorted(year_stats):
        agg = year_stats[y]
        years.append(
            {
                **agg,
                "published": published_yearly.get(y, 0),
                "success_pct": round(wilson_success_pct(agg["correct"], agg["total"]), 1),
                "weighted_success_pct": round(weighted_success_pct(agg["correct"], agg["total"], global_pct), 1),
            }
        )

    course_result = await db.execute(
        select(
            Submission.course_id,
            func.count(Submission.id).label("total"),
            func.count(Submission.id).filter(Submission.status == "correct").label("correct"),
            func.count(func.distinct(Submission.user_id)).label("students"),
        )
        .where(Submission.course_id.in_(selected_course_ids), Submission.is_author.is_(False))
        .group_by(Submission.course_id)
    )
    course_rows = course_result.all()

    course_by_id = {c.id: c for c in courses}

    by_course = []
    for course_row in course_rows:
        course_obj = course_by_id.get(course_row.course_id)
        by_course.append(
            {
                "course_id": course_row.course_id,
                "stepik_course_id": course_obj.stepik_course_id if course_obj else 0,
                "title": course_obj.title if course_obj else "Unknown",
                "total": course_row.total,
                "correct": course_row.correct,
                "students": course_row.students,
                "published": published_per_course.get(course_obj.stepik_course_id, 0) if course_obj else 0,
                "success_pct": round(wilson_success_pct(course_row.correct, course_row.total), 1),
                "weighted_success_pct": round(
                    weighted_success_pct(course_row.correct, course_row.total, global_pct), 1
                ),
            }
        )

    return {
        "months": months,
        "by_course": by_course,
        "years": years,
        "published_total": sum(published_monthly.values()),
    }


@router.get("/active-students")
async def get_active_students(
    user: User = Depends(get_user),
    db: AsyncSession = Depends(get_db),
    course_ids: str = Query(None),
):
    _, selected_course_ids = await get_courses_for_user(db, user, parse_course_ids(course_ids))

    if not selected_course_ids:
        return {"months": []}

    per_course = await db.execute(
        select(
            extract("year", Submission.submission_time).label("year"),
            extract("month", Submission.submission_time).label("month"),
            Submission.course_id,
            func.count(func.distinct(Submission.user_id)).label("cnt"),
        )
        .where(
            Submission.course_id.in_(selected_course_ids),
            Submission.is_author.is_(False),
            Submission.user_id.isnot(None),
        )
        .group_by("year", "month", Submission.course_id)
        .order_by("year", "month")
    )
    per_course_rows = per_course.all()

    monthly: dict[tuple[int, int], int] = {}
    for row in per_course_rows:
        y, m = int(row.year), int(row.month)
        key = (y, m)
        monthly[key] = monthly.get(key, 0) + row.cnt

    all_unique = await db.execute(
        select(
            extract("year", Submission.submission_time).label("year"),
            extract("month", Submission.submission_time).label("month"),
            func.count(func.distinct(Submission.user_id)).label("cnt"),
        )
        .where(
            Submission.course_id.in_(selected_course_ids),
            Submission.is_author.is_(False),
            Submission.user_id.isnot(None),
        )
        .group_by("year", "month")
        .order_by("year", "month")
    )
    all_unique_rows = all_unique.all()
    unique_map = {(int(r.year), int(r.month)): r.cnt for r in all_unique_rows}

    months = []
    for y, m in sorted(monthly.keys()):
        months.append(
            {
                "month": format_month_label(m, y),
                "year": y,
                "month_num": m,
                "dark": monthly[(y, m)],
                "light": unique_map.get((y, m), 0),
            }
        )

    return {"months": months}


@router.get("/certificates")
async def get_certificates(
    user: User = Depends(get_user),
    db: AsyncSession = Depends(get_db),
    course_ids: str = Query(None),
):
    """Certificates issued per month: dark = total, light = regular (no distinction).

    «С отличием» = overlap (dark − light) in the chart. Reads mart_certificates
    (year/month/type denormalized by transform_certificates).
    """
    parsed = parse_course_ids(course_ids)
    # Всегда ограничиваем курсами пользователя: без этого график показывал
    # сертификаты любых аккаунтов, чьи курсы лежат в общей витрине.
    courses, _ = await get_courses_for_user(db, user, parsed)
    stepik_ids = sorted(c.stepik_course_id for c in courses)
    if not stepik_ids:
        return {"months": []}
    placeholders, params = in_clause(stepik_ids, "cid")
    stmt = f"SELECT year, month, type FROM mart_certificates WHERE stepik_course_id IN ({placeholders})"

    rows = (await db.execute(text(stmt), params)).all()
    monthly: dict[str, int] = {}
    distinction_monthly: dict[str, int] = {}
    for year, month, ctype in rows:
        if year is None or month is None:
            continue
        try:
            key = f"{int(year)}-{int(month):02d}"
        except (TypeError, ValueError):
            continue
        monthly[key] = monthly.get(key, 0) + 1
        if str(ctype or "").strip().lower() == "distinction":
            distinction_monthly[key] = distinction_monthly.get(key, 0) + 1

    months_res = []
    for key in sorted(monthly):
        y_str, m_str = key.split("-")
        y, m = int(y_str), int(m_str)
        total = monthly[key]
        months_res.append(
            {
                "month": format_month_label(m, y),
                "year": y,
                "month_num": m,
                "dark": total,
                "light": total - distinction_monthly.get(key, 0),
            }
        )
    return {"months": months_res}
