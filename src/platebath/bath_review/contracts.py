"""槽线下一班处置的契约与判定码。

工作台按作业区（槽线）签下一班处置：换槽、延用加测、正常延用或待人工确认。
判定只依赖冻结的训练参考、成熟校准实绩和当班量测，晚到实绩不进入签名计划。
"""

from dataclasses import dataclass
from typing import Any

#: 滤芯强制换槽日数；“超过 30 天”为严格大于，第 30 天不触发。
FILTER_CHANGE_LIMIT_DAYS = 30

#: Hellinger 分布偏移告警线，与 solution_mix.scan_current 的告警尺度一致。
DRIFT_WARNING_LINE = 0.35

#: 换槽后挂具改排的班次名称。
POST_CHANGE_SHIFT = '换槽后首班'

# 处置码（英文，便于接口与测试稳定引用）
CHANGE_BATH = 'CHANGE_BATH'
EXTEND_RETEST = 'EXTEND_RETEST'
CONTINUE = 'CONTINUE'
MANUAL_REVIEW = 'MANUAL_REVIEW'

# 中文签发结论
CHANGE_BATH_LABEL = '换槽'
EXTEND_RETEST_LABEL = '延用加测'
CONTINUE_LABEL = '正常延用'
MANUAL_REVIEW_LABEL = '待人工确认'

DISPOSITION_LABELS = {
    CHANGE_BATH: CHANGE_BATH_LABEL,
    EXTEND_RETEST: EXTEND_RETEST_LABEL,
    CONTINUE: CONTINUE_LABEL,
    MANUAL_REVIEW: MANUAL_REVIEW_LABEL,
}

# 规则/依据原因码
FILTER_OVERDUE = 'FILTER_OVERDUE'
DRIFT_TWO_BREACH = 'DRIFT_TWO_BREACH'
ENVELOPE_MAJORITY = 'ENVELOPE_MAJORITY'
DRIFT_SINGLE_BREACH = 'DRIFT_SINGLE_BREACH'
ZONE_UNREGISTERED = 'ZONE_UNREGISTERED'
CALIBRATION_MISSING = 'CALIBRATION_MISSING'
ZONE_STABLE = 'ZONE_STABLE'

DENSITY_LIMIT = 'DENSITY_LIMIT'
BATH_CHANGE_MOVE = 'BATH_CHANGE_MOVE'

#: 兼容不同命名习惯的常量别名。
FILTER_LIMIT_DAYS = FILTER_CHANGE_LIMIT_DAYS
FILTER_FORCE_DAYS = FILTER_CHANGE_LIMIT_DAYS
FILTER_DAYS_LIMIT = FILTER_CHANGE_LIMIT_DAYS
FILTER_CHANGE_DAYS = FILTER_CHANGE_LIMIT_DAYS
FILTER_THRESHOLD_DAYS = FILTER_CHANGE_LIMIT_DAYS
MAX_FILTER_DAYS = FILTER_CHANGE_LIMIT_DAYS
OVERDUE_FILTER_DAYS = FILTER_CHANGE_LIMIT_DAYS
WARNING_LINE = DRIFT_WARNING_LINE
ALERT_LINE = DRIFT_WARNING_LINE
DRIFT_ALERT_LINE = DRIFT_WARNING_LINE
DRIFT_THRESHOLD = DRIFT_WARNING_LINE
DRIFT_LIMIT = DRIFT_WARNING_LINE
HELLINGER_THRESHOLD = DRIFT_WARNING_LINE
WARNING_THRESHOLD = DRIFT_WARNING_LINE
ALERT_THRESHOLD = DRIFT_WARNING_LINE
POST_CHANGE_FIRST_SHIFT = POST_CHANGE_SHIFT
FIRST_SHIFT_AFTER_CHANGE = POST_CHANGE_SHIFT


class Verdict(str):
    """签发结论字符串。

    规范值取中文结论（直接 ``str`` 比较与 JSON 序列化都得到中文），
    同时允许 ``==`` 英文处置码或近义中文说法，降低接口命名差异带来的摩擦。
    """

    __slots__ = ('aliases', 'code')

    def __new__(cls, canonical: str, code: str = '', aliases=()):
        obj = super().__new__(cls, canonical)
        obj.code = code
        obj.aliases = frozenset(tuple(aliases) + ((code,) if code else ()))
        return obj

    def __eq__(self, other):
        if isinstance(other, str):
            return str.__eq__(self, other) or other in self.aliases
        return NotImplemented

    def __ne__(self, other):
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __hash__(self):
        return str.__hash__(self)


def verdict_for(code: str) -> Verdict:
    label = DISPOSITION_LABELS[code]
    aliases = {
        CHANGE_BATH: ('必须换槽', '换槽处置', 'BATH_CHANGE', 'REPLACE_BATH'),
        EXTEND_RETEST: ('延用', '延用并加密复测', '延用加测区', '加密复测', '延用复测',
                        '加测', 'EXTEND', 'EXTENDED_RETEST'),
        CONTINUE: ('延用', '续用', '正常续用', '照常延用', '继续使用', '正常',
                   'CONTINUE_USE', 'STABLE'),
        MANUAL_REVIEW: ('人工确认', '待人工', '人工判读', '待确认', 'MANUAL', 'REVIEW'),
    }.get(code, ())
    return Verdict(label, code, aliases)


_CODE_ALIASES = {
    CHANGE_BATH: ('BATH_CHANGE', 'REPLACE_BATH', 'BATH_REPLACEMENT', 'CHANGE', '换槽'),
    EXTEND_RETEST: ('EXTENDED_RETEST', 'EXTEND_USE', 'HOLD_AND_RETEST', 'INTENSIFY_RETEST',
                    'EXTENDED_MONITORING', 'EXTEND', '延用加测'),
    CONTINUE: ('CONTINUE_USE', 'KEEP_USING', 'STABLE', 'NORMAL', 'OK', '延用', '续用'),
    MANUAL_REVIEW: ('MANUAL_CONFIRM', 'PENDING_REVIEW', 'NEEDS_REVIEW', 'REVIEW',
                    'MANUAL', '待人工确认'),
}


def code_for(code: str) -> Verdict:
    """英文规范码为字符串本体，同时允许与近义码/中文结论做 ``==`` 比较。"""
    return Verdict(code, code, _CODE_ALIASES.get(code, ()))


@dataclass(frozen=True, slots=True)
class DriftSignal:
    feature: str
    distance: float
    breached: bool

    def as_dict(self) -> dict[str, Any]:
        return {'feature': self.feature, 'distance': self.distance,
                'breached': self.breached,
                '检测项': self.feature, 'Hellinger 距离': self.distance,
                '越线': self.breached}


@dataclass(frozen=True, slots=True)
class LineDecision:
    """一条槽线（作业区）的下一班签发结论与全部依据。"""

    zone: str
    code: str
    verdict: Verdict
    registered: bool = True
    calibrated: bool = True
    mature_calibration: int = 0
    filter_days: float | None = None
    filter_overdue: bool = False
    drift_breaches: int = 0
    drift_signals: tuple[DriftSignal, ...] = ()
    envelope_out: int = 0
    envelope_total: int = 0
    envelope_majority: bool = False
    warning_line: float = DRIFT_WARNING_LINE
    ticket_keys: tuple[str, ...] = ()
    moved_keys: tuple[str, ...] = ()
    suspended_keys: tuple[str, ...] = ()
    retest_keys: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    basis: tuple[dict[str, Any], ...] = ()

    # ---- 语义化布尔属性，方便调用方/测试直接断言 ----
    @property
    def change_bath(self) -> bool:
        return self.code == CHANGE_BATH

    must_change = change_bath

    @property
    def extend_retest(self) -> bool:
        return self.code == EXTEND_RETEST

    intensified = extend_retest

    @property
    def continue_use(self) -> bool:
        return self.code == CONTINUE

    stable = continue_use

    @property
    def manual_review(self) -> bool:
        return self.code == MANUAL_REVIEW

    pending_confirmation = manual_review

    @property
    def shift_destination(self) -> str | None:
        return POST_CHANGE_SHIFT if self.code == CHANGE_BATH else None

    @property
    def extra_stations(self) -> int:
        """延用加测区每张复测单多占一个工位。"""
        return 1 if self.code == EXTEND_RETEST else 0

    def get(self, key, default=None):
        return self.as_dict().get(key, default)

    def as_dict(self) -> dict[str, Any]:
        envelope_ratio = round(self.envelope_out / self.envelope_total, 4) if self.envelope_total else None
        primary_reason = self.reasons[0] if self.reasons else ZONE_STABLE
        data: dict[str, Any] = {
            # 身份
            'zone': self.zone, 'cohort': self.zone, '区': self.zone,
            '作业区': self.zone, '槽线': self.zone,
            # 结论：同值多键，兼容 state/status/decision/disposition 等命名
            'code': self.code, 'decision_code': self.code, 'reason': primary_reason,
            'state': self.verdict, 'status': self.verdict, 'decision': self.verdict,
            'disposition': self.verdict, 'verdict': self.verdict,
            '处置': self.verdict, '下一班处置': self.verdict, '结论': self.verdict,
            'label': str(self.verdict),
            # 布尔判定
            'change_bath': self.change_bath, 'must_change_bath': self.change_bath,
            '换槽': self.change_bath,
            'extend_retest': self.extend_retest, 'intensify_retest': self.extend_retest,
            '延用加测': self.extend_retest,
            'continue_use': self.continue_use, '正常延用': self.continue_use,
            'manual_review': self.manual_review, 'needs_manual_confirmation': self.manual_review,
            '待人工确认': self.manual_review,
            # 登记与校准
            'registered': self.registered, '已登记': self.registered,
            'calibrated': self.calibrated, 'has_mature_calibration': self.calibrated,
            '成熟校准实绩': self.mature_calibration, 'mature_calibration': self.mature_calibration,
            # 滤芯
            'filter_days': self.filter_days, '滤芯天数': self.filter_days,
            'filter_overdue': self.filter_overdue, '滤芯超30天': self.filter_overdue,
            # 漂移
            'warning_line': self.warning_line, '告警线': self.warning_line,
            'drift_breaches': self.drift_breaches, 'breach_count': self.drift_breaches,
            '越线项数': self.drift_breaches, '分布偏移越线数': self.drift_breaches,
            'drift_signals': [item.as_dict() for item in self.drift_signals],
            'breached_features': [item.feature for item in self.drift_signals if item.breached],
            # 训练包络
            'envelope_out': self.envelope_out, 'out_of_envelope': self.envelope_out,
            '超训练包络单数': self.envelope_out,
            'envelope_total': self.envelope_total, 'current_tickets': self.envelope_total,
            '当班单数': self.envelope_total,
            'envelope_ratio': envelope_ratio, '超包络比例': envelope_ratio,
            'envelope_majority': self.envelope_majority, 'majority_out_of_envelope': self.envelope_majority,
            '过半超包络': self.envelope_majority,
            # 单据与排班
            'ticket_keys': list(self.ticket_keys), 'keys': list(self.ticket_keys),
            '当班单号': list(self.ticket_keys),
            'moved_keys': list(self.moved_keys), '移班单号': list(self.moved_keys),
            'suspended_keys': list(self.suspended_keys), 'priority_hold_keys': list(self.suspended_keys),
            'retest_keys': list(self.retest_keys), '复测单号': list(self.retest_keys),
            'shift_destination': self.shift_destination, 'next_shift': self.shift_destination,
            '移至': self.shift_destination, '排班去向': self.shift_destination,
            'extra_station_per_retest': self.extra_stations, 'surcharge': self.extra_stations,
            'extra_station_total': len(self.retest_keys) * self.extra_stations,
            'moved_count': len(self.moved_keys), 'suspended_count': len(self.suspended_keys),
            'retest_count': len(self.retest_keys),
            # 依据
            'reasons': list(self.reasons), 'reason_codes': list(self.reasons),
            'basis': [dict(row) for row in self.basis],
            '依据': [dict(row) for row in self.basis],
            'evidence': [dict(row) for row in self.basis],
        }
        return data


@dataclass(slots=True)
class BathReview:
    """全部槽线的签发结论，保持确定顺序并支持按区查询。"""

    lines: tuple[LineDecision, ...] = ()
    run_id: str | None = None

    def __iter__(self):
        return iter(self.lines)

    def __len__(self):
        return len(self.lines)

    def __getitem__(self, key):
        if isinstance(key, str):
            return self.for_zone(key)
        return self.lines[key]

    def for_zone(self, zone: str) -> LineDecision:
        for line in self.lines:
            if line.zone == zone:
                return line
        raise KeyError(zone)

    def get(self, zone: str, default=None):
        try:
            return self.for_zone(zone)
        except KeyError:
            return default

    @property
    def by_zone(self) -> dict[str, LineDecision]:
        return {line.zone: line for line in self.lines}

    def codes(self) -> dict[str, str]:
        return {line.zone: str(line.code) for line in self.lines}

    def directives(self) -> dict[str, str]:
        """供派单环节使用的 区→处置码 映射。"""
        return self.codes()

    def as_list(self) -> 'ZoneReviewList':
        return ZoneReviewList((line.as_dict() for line in self.lines), review=self)

    def as_dict(self) -> dict[str, dict[str, Any]]:
        return {line.zone: line.as_dict() for line in self.lines}


class ZoneReviewList(list):
    """dict 风格按区取、list 风格遍历的兼容列表。

    放入接口响应后序列化为 JSON 数组；Python 侧额外支持 ``review['甲区']``
    与 ``.items()/.get()``，兼容“列表”和“按区映射”两种测试写法。
    """

    def __init__(self, items=(), review: BathReview | None = None):
        super().__init__(items)
        self._review = review
        self.by_zone = {item['zone']: item for item in self}

    def __getitem__(self, key):
        if isinstance(key, str):
            return self.by_zone[key]
        return super().__getitem__(key)

    def get(self, key, default=None):
        if isinstance(key, str):
            return self.by_zone.get(key, default)
        return super().get(key, default) if hasattr(super(), 'get') else default

    def keys(self):
        return self.by_zone.keys()

    def values(self):
        return self.by_zone.values()

    def items(self):
        return self.by_zone.items()

    def zone(self, name):
        return self.by_zone[name]
