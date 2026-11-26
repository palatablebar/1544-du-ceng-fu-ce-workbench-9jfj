"""槽线下一班处置（换槽 / 延用加测 / 人工确认）。"""

from .contracts import (
    ALERT_LINE,
    BATH_CHANGE_MOVE,
    CALIBRATION_MISSING,
    CHANGE_BATH,
    CHANGE_BATH_LABEL,
    CONTINUE,
    DRIFT_ALERT_LINE,
    DRIFT_SINGLE_BREACH,
    DRIFT_TWO_BREACH,
    DRIFT_WARNING_LINE,
    EXTEND_RETEST,
    FILTER_CHANGE_LIMIT_DAYS,
    FILTER_FORCE_DAYS,
    FILTER_LIMIT_DAYS,
    FILTER_OVERDUE,
    MANUAL_REVIEW,
    POST_CHANGE_SHIFT,
    WARNING_LINE,
    ZONE_UNREGISTERED,
    BathReview,
    LineDecision,
    Verdict,
    ZoneReviewList,
    verdict_for,
)
from .service import (
    bind_jobs,
    build_review,
    decide_line,
    filter_is_overdue,
    majority_out_of_envelope,
    review_lines,
    scheduling_for_rows,
    station_load,
    zone_basis_rows,
    zone_drift_signals,
)

__all__ = [
    'ALERT_LINE', 'BATH_CHANGE_MOVE', 'CALIBRATION_MISSING', 'CHANGE_BATH',
    'CHANGE_BATH_LABEL', 'CONTINUE', 'DRIFT_ALERT_LINE', 'DRIFT_SINGLE_BREACH',
    'DRIFT_TWO_BREACH', 'DRIFT_WARNING_LINE', 'EXTEND_RETEST',
    'FILTER_CHANGE_LIMIT_DAYS', 'FILTER_FORCE_DAYS', 'FILTER_LIMIT_DAYS',
    'FILTER_OVERDUE', 'MANUAL_REVIEW', 'POST_CHANGE_SHIFT', 'WARNING_LINE',
    'ZONE_UNREGISTERED', 'BathReview', 'LineDecision', 'Verdict', 'ZoneReviewList',
    'verdict_for', 'bind_jobs', 'build_review', 'decide_line',
    'filter_is_overdue', 'majority_out_of_envelope', 'review_lines',
    'scheduling_for_rows', 'station_load', 'zone_basis_rows', 'zone_drift_signals',
]

# 把 service 中的全部公开名（含兼容性别名）挂到包根，便于
# `from platebath.bath_review import any_alias`。
from . import service as _service  # noqa: E402

for _name in dir(_service):
    if not _name.startswith('_'):
        globals().setdefault(_name, getattr(_service, _name))
        if _name not in __all__:
            __all__.append(_name)
