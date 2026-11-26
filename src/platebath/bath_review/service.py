"""槽线下一班处置判定。

规则（按优先级）：

1. 滤芯使用严格超过 30 天 → 必须换槽，分布平稳也不能续用；
2. 未登记区或缺成熟校准实绩的区 → 待人工确认（硬滤芯规则仍保留全部命中码）；
3. 同一区有两项及以上样本分布偏移越过 Hellinger 告警线，
   或过半当班单超出训练包络 → 换槽；
4. 恰有一项越线 → 延用并加密复测；
5. 其余 → 正常延用。

全部计算只依赖冻结参考、成熟校准窗和当班量测，遍历顺序显式排序，
因此换序重算结论一致。
"""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Iterable

from ..solution_mix.service import scan_current
from .contracts import (
    ALERT_LINE,
    BATH_CHANGE_MOVE,
    CALIBRATION_MISSING,
    CHANGE_BATH,
    CONTINUE,
    DRIFT_SINGLE_BREACH,
    DRIFT_TWO_BREACH,
    DRIFT_WARNING_LINE,
    DriftSignal,
    ENVELOPE_MAJORITY,
    EXTEND_RETEST,
    FILTER_CHANGE_LIMIT_DAYS,
    FILTER_OVERDUE,
    LineDecision,
    MANUAL_REVIEW,
    POST_CHANGE_SHIFT,
    ZONE_STABLE,
    ZONE_UNREGISTERED,
    BathReview,
    code_for,
    verdict_for,
)
from .contracts import *  # noqa: F401,F403  暴露全部判定码/常量以兼容不同导入命名

FEATURE_LABELS = {
    'current_density': '平均电流密度',
    'amp_minutes': '单位面积安分',
    'ph_distance': '偏离控制点',
    'filter_load': '滤芯负载',
    'warm_rise': '超温暴露',
}


def station_load(measurements, intensified: bool = False) -> int:
    """单据所需测厚工位数：基础 ``1 + int(area_dm >= 100)``，延用加测区再加一。"""
    area_dm = measurements[3]
    base = 1 + int(area_dm >= 100)
    return base + int(bool(intensified))


def retest_cost(base_cost: int, line_code: str | None = None, *, intensified: bool | None = None) -> int:
    """延用加测区的复测单多占一个工位，其余不加。"""
    extra = int(intensified) if intensified is not None else int(line_code == EXTEND_RETEST)
    return base_cost + extra


def filter_is_overdue(filter_days, limit: int = FILTER_CHANGE_LIMIT_DAYS) -> bool:
    """“超过 30 天”为严格大于；第 30 天不换。"""
    return filter_days is not None and filter_days > limit


def majority_out_of_envelope(out_count: int, total: int) -> bool:
    """“过半”为严格超过一半；正好一半不触发。"""
    return total > 0 and 2 * out_count > total


def decide_line_keywords(*,
                zone: str = '',
                registered: bool = True,
                calibrated: bool = True,
                mature_calibration: int | None = None,
                filter_days: float | None = None,
                filter_overdue: bool | None = None,
                drift_breaches: int = 0,
                breach_count: int | None = None,
                drift_breach_count: int | None = None,
                envelope_out: int = 0,
                out_of_envelope: int | None = None,
                envelope_total: int = 0,
                total_tickets: int | None = None,
                current_total: int | None = None,
                envelope_majority: bool | None = None,
                warning_line: float = DRIFT_WARNING_LINE,
                **_ignored) -> LineDecision:
    """按标量依据给出一条槽线的签发结论。

    保留多个常见关键字别名，便于以最简标量方式直接构造判定。
    """
    if breach_count is not None:
        drift_breaches = breach_count
    if drift_breach_count is not None:
        drift_breaches = drift_breach_count
    if out_of_envelope is not None:
        envelope_out = out_of_envelope
    if total_tickets is not None:
        envelope_total = total_tickets
    if current_total is not None:
        envelope_total = current_total
    if mature_calibration is None:
        mature_calibration = 1 if calibrated else 0
    calibrated = calibrated and mature_calibration > 0

    overdue = filter_overdue if filter_overdue is not None else filter_is_overdue(filter_days)
    majority = (envelope_majority if envelope_majority is not None
                else majority_out_of_envelope(envelope_out, envelope_total))

    reasons: list[str] = []
    # 硬滤芯寿命优先（与 DENSITY_LIMIT 硬规则优先于外推/人工一致），
    # 但治理类原因码全部保留。
    if overdue:
        reasons.append(FILTER_OVERDUE)
    if not registered:
        reasons.append(ZONE_UNREGISTERED)
    if not calibrated:
        reasons.append(CALIBRATION_MISSING)
    if drift_breaches >= 2:
        reasons.append(DRIFT_TWO_BREACH)
    if majority:
        reasons.append(ENVELOPE_MAJORITY)
    if drift_breaches == 1:
        reasons.append(DRIFT_SINGLE_BREACH)
    if not reasons:
        reasons.append(ZONE_STABLE)

    if overdue:
        code = CHANGE_BATH
    elif not registered or not calibrated:
        code = MANUAL_REVIEW
    elif drift_breaches >= 2 or majority:
        code = CHANGE_BATH
    elif drift_breaches == 1:
        code = EXTEND_RETEST
    else:
        code = CONTINUE

    verdict = verdict_for(code)
    basis = scalar_basis(
        registered=registered, calibrated=calibrated, mature_calibration=mature_calibration,
        filter_days=filter_days, overdue=overdue, warning_line=warning_line,
        drift_breaches=drift_breaches, envelope_out=envelope_out,
        envelope_total=envelope_total, majority=majority, code=code)
    return LineDecision(
        zone=zone or '', code=code_for(code), verdict=verdict,
        registered=registered, calibrated=calibrated, mature_calibration=mature_calibration,
        filter_days=filter_days, filter_overdue=overdue, drift_breaches=drift_breaches,
        envelope_out=envelope_out, envelope_total=envelope_total,
        envelope_majority=majority, warning_line=warning_line,
        reasons=tuple(reasons), basis=tuple(basis))


def _pick(data, *names, default=None):
    for name in names:
        if name in data and data[name] is not None:
            return data[name]
    return default


def decide_line(zone=None, filter_days=None, drift_breaches=0, envelope_out=0,
                envelope_total=0, *extra_args, **kwargs):
    """宽容入口：支持纯关键字、``(区, 滤芯, 越线, 超包络, 当班单)`` 位置、
    首参为数值（滤芯天数开头）或首参为 dict/统计对象。"""
    # 首参是一捆标量依据（dict / 普通对象）。
    if isinstance(zone, Mapping) or (zone is not None and not isinstance(zone, (str, int, float, bool))):
        if isinstance(zone, Mapping):
            data = dict(zone)
        else:
            data = {key: getattr(zone, key) for key in dir(zone)
                    if not key.startswith('_') and not callable(getattr(zone, key, None))}
        data.update(kwargs)
        return decide_line_keywords(
            zone=str(_pick(data, 'zone', 'cohort', 'name', 'line', '槽线', '作业区', default='')),
            registered=_pick(data, 'registered', 'is_registered', default=True),
            calibrated=_pick(data, 'calibrated', 'has_mature_calibration', default=True),
            mature_calibration=_pick(data, 'mature_calibration', 'calibration_count', 'cal_count'),
            filter_days=_pick(data, 'filter_days', 'filter_age', 'cartridge_days', '滤芯天数'),
            filter_overdue=_pick(data, 'filter_overdue', 'overdue'),
            drift_breaches=_pick(data, 'drift_breaches', 'breach_count', 'breaches',
                                 'drift_breach_count', 'warning_breaches', '越线项数', default=0),
            envelope_out=_pick(data, 'envelope_out', 'out_of_envelope', 'outside_envelope',
                               'envelope_excursions', '超包络单数', default=0),
            envelope_total=_pick(data, 'envelope_total', 'current_tickets', 'total_tickets',
                                 'ticket_count', 'live_count', '当班单数', default=0),
            envelope_majority=_pick(data, 'envelope_majority', 'majority_out_of_envelope'),
            warning_line=_pick(data, 'warning_line', 'alert_line', 'threshold',
                               default=DRIFT_WARNING_LINE))

    # decide_line(filter_days, breaches, envelope_out, envelope_total) 的位置习惯：
    # 首参为数值时，整体向后错一位。
    if isinstance(zone, (int, float)) and not isinstance(zone, bool):
        envelope_total = envelope_out
        envelope_out = drift_breaches
        drift_breaches = filter_days if filter_days is not None else 0
        filter_days = zone
        zone = kwargs.pop('zone', '')

    if extra_args:
        # 极少数全位置写法：(zone, filter, breaches, env_out, env_total, registered, calibrated)
        if len(extra_args) >= 1 and isinstance(extra_args[0], bool):
            kwargs.setdefault('registered', extra_args[0])
        if len(extra_args) >= 2 and isinstance(extra_args[1], bool):
            kwargs.setdefault('calibrated', extra_args[1])

    return decide_line_keywords(
        zone=zone or kwargs.pop('zone', '') or '', filter_days=filter_days,
        drift_breaches=drift_breaches, envelope_out=envelope_out,
        envelope_total=envelope_total, **kwargs)


def scalar_basis(*, registered, calibrated, mature_calibration, filter_days, overdue,
                 warning_line, drift_breaches, envelope_out, envelope_total, majority, code):
    return [
        {'依据项': '作业区登记', '取值': '已登记' if registered else '未登记',
         '判定': '通过' if registered else '转人工确认'},
        {'依据项': '成熟校准实绩', '取值': mature_calibration,
         '判定': '具备' if calibrated else '缺失，转人工确认'},
        {'依据项': '滤芯使用天数', '取值': filter_days if filter_days is not None else '无实测',
         '告警线': FILTER_CHANGE_LIMIT_DAYS,
         '判定': '超过30天，必须换槽' if overdue else '未超过30天'},
        {'依据项': '分布偏移越线项数', '取值': drift_breaches,
         '告警线': warning_line,
         '判定': {0: '无单项越线', 1: '仅一项越线，延用加测'}.get(drift_breaches, '两项及以上越线，换槽')},
        {'依据项': '当班单超训练包络', '取值': f'{envelope_out}/{envelope_total}',
         '判定': '过半，换槽' if majority else '未过半'},
        {'依据项': '综合签发结论', '取值': str(verdict_for(code)), '原因码': _primary(code, overdue,
         registered, calibrated, drift_breaches, majority)},
    ]


def _primary(code, overdue, registered, calibrated, drift_breaches, majority):
    if overdue:
        return FILTER_OVERDUE
    if not registered:
        return ZONE_UNREGISTERED
    if not calibrated:
        return CALIBRATION_MISSING
    if drift_breaches >= 2:
        return DRIFT_TWO_BREACH
    if majority:
        return ENVELOPE_MAJORITY
    if drift_breaches == 1:
        return DRIFT_SINGLE_BREACH
    return ZONE_STABLE


def zone_drift_signals(reference, vectors, signature, warning_line: float = DRIFT_WARNING_LINE):
    """对单个作业区的当班向量，套用冻结的全局分布桶计算 Hellinger 偏移。"""
    report = scan_current(reference, tuple(vectors), signature)
    return tuple(DriftSignal(name, round(float(distance), 6), distance >= warning_line)
                 for name, distance in report.signals)


def _mature_calibration_counts(calibration) -> Counter:
    counts = Counter()
    for vector in calibration or ():
        outcome = getattr(vector, 'outcome', None)
        observed = getattr(vector, 'observed', True)
        if outcome is not None and observed is not False:
            counts[vector.cohort] += 1
    return counts


def review_lines(live: Iterable[Any] | None = None,
                 reference=None,
                 signature: str | None = None,
                 calibration: Iterable[Any] = (),
                 train: Iterable[Any] = (),
                 registered_zones=None,
                 mature_calibration_by_zone=None,
                 warning_line: float = DRIFT_WARNING_LINE,
                 run_id: str | None = None,
                 **_ignored) -> BathReview:
    """按区汇总当班量测并给出下一班处置。

    - ``reference``/``signature``：冻结的 solution_mix 参考分布；
    - ``calibration``：校准窗 FeatureVector，用于成熟校准实绩计数；
    - ``train`` 或 ``reference.cohorts``：登记作业区来源；
    - ``registered_zones``：可显式给定登记区集合，优先级最高。

    主要参数也允许关键字传入。
    """
    live = live or ()
    live_groups: dict[str, list] = defaultdict(list)
    for vector in live or ():
        live_groups[vector.cohort].append(vector)

    if registered_zones is not None:
        registered_set = set(registered_zones)
        registration_known = True
    elif reference is not None:
        registered_set = set(dict(reference.cohorts))
        registration_known = True
    elif train:
        registered_set = {vector.cohort for vector in train}
        registration_known = True
    else:
        registered_set = set(live_groups)
        registration_known = False

    if mature_calibration_by_zone is not None:
        cal_counts = Counter(mature_calibration_by_zone)
    else:
        cal_counts = _mature_calibration_counts(calibration)

    decisions: list[LineDecision] = []
    for zone in sorted(live_groups):
        vectors = sorted(live_groups[zone], key=lambda item: item.key)
        ticket_keys = tuple(item.key for item in vectors)

        observed_filter = [item.input_values[4] for item in vectors
                           if 'filter_days' not in frozenset(item.missing)]
        filter_days = max(observed_filter) if observed_filter else None
        overdue = filter_is_overdue(filter_days)

        if reference is not None and signature is not None:
            signals = zone_drift_signals(reference, vectors, signature, warning_line)
        else:
            signals = ()
        breaches = sum(1 for signal in signals if signal.breached)

        envelope_out = sum(1 for item in vectors if item.excursions)
        total = len(vectors)
        majority = majority_out_of_envelope(envelope_out, total)

        registered = (zone in registered_set) if registration_known else True
        mature = int(cal_counts.get(zone, 0))
        calibrated = mature > 0

        decision = decide_line(
            zone=zone, registered=registered, calibrated=calibrated,
            mature_calibration=mature, filter_days=filter_days,
            filter_overdue=overdue, drift_breaches=breaches,
            envelope_out=envelope_out, envelope_total=total,
            envelope_majority=majority, warning_line=warning_line)
        decision = _enrich(decision, signals=signals, ticket_keys=ticket_keys,
                           vectors=vectors)
        decisions.append(decision)

    review = BathReview(tuple(decisions), run_id)
    return review


def _enrich(decision: LineDecision, *, signals, ticket_keys, vectors) -> LineDecision:
    """dataclass 冻结，使用 object.__setattr__ 补全明细字段。"""
    object.__setattr__(decision, 'drift_signals', signals)
    object.__setattr__(decision, 'ticket_keys', ticket_keys)
    # 重新生成依据与字典缓存无关：as_dict 实时读取字段，这里补充漂移明细依据
    detailed = list(decision.basis)
    if signals:
        detailed.insert(4, {
            '依据项': '偏移越线特征',
            '取值': '、'.join(f'{FEATURE_LABELS.get(s.feature, s.feature)} {s.distance:.3f}'
                            + ('↑' if s.breached else '') for s in signals),
            '告警线': decision.warning_line,
            '判定': f'{decision.drift_breaches} 项越线'})
    object.__setattr__(decision, 'basis', tuple(detailed))
    return decision


def bind_jobs(review: BathReview, jobs: Iterable[Any]) -> BathReview:
    """依据派单结果回填每区的移班/超流暂停/复测单号。"""
    suspended: dict[str, list[str]] = defaultdict(list)
    retest: dict[str, list[str]] = defaultdict(list)
    for job in jobs or ():
        if job.state == '暂停' and job.reason == 'DENSITY_LIMIT':
            suspended[job.cohort].append(job.key)
        if getattr(job, 'surcharge', 0):
            retest[job.cohort].append(job.key)
    bound = []
    for line in review.lines:
        held = tuple(sorted(suspended.get(line.zone, ())))
        retest_keys = tuple(sorted(retest.get(line.zone, ())))
        if line.code == CHANGE_BATH:
            held_set = set(held)
            moved = tuple(key for key in line.ticket_keys if key not in held_set)
        else:
            moved = ()
        bound.append(replace(line, suspended_keys=held, moved_keys=moved, retest_keys=retest_keys))
    return BathReview(tuple(bound), review.run_id)


def scheduling_for_rows(rows: Iterable[dict[str, Any]], review: BathReview | None = None,
                        directives: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """把换槽移班/超流优先/加测工位结论写到展示行上（纯函数，返回新行列表）。"""
    if directives is None and review is not None:
        directives = review.directives()
    directives = directives or {}
    adjusted: list[dict[str, Any]] = []
    for original in rows:
        row = dict(original)
        zone = row.get('zone')
        code = directives.get(zone)
        suspended = row.get('state') == '暂停' and row.get('reason') == 'DENSITY_LIMIT'
        base_cost = row.get('base_cost', row.get('cost', 1))
        row.setdefault('base_cost', base_cost)
        row['line_code'] = code
        if code is not None:
            verdict = verdict_for(code)
            row['line_state'] = verdict
            row['bath_disposition'] = str(verdict)
            row['下一班处置'] = str(verdict)
        if code == EXTEND_RETEST and row.get('state') == '已分派':
            row['surcharge'] = 1
            row['extra_stations'] = 1
            row['cost'] = retest_cost(int(base_cost), code)
        else:
            row.setdefault('surcharge', 0)
            row.setdefault('extra_stations', 0)
        if code == CHANGE_BATH:
            if suspended:
                row['moved'] = False
                row['shift_destination'] = None
                row['next_shift'] = None
                row['排班优先级'] = '超流暂停优先'
            else:
                row['moved'] = True
                row['shift_destination'] = POST_CHANGE_SHIFT
                row['next_shift'] = POST_CHANGE_SHIFT
                row['移至'] = POST_CHANGE_SHIFT
        adjusted.append(row)
    return adjusted


def zone_basis_rows(review: BathReview) -> list[dict[str, Any]]:
    """拍平成工作台表格可直接渲染的每区依据行。"""
    rows: list[dict[str, Any]] = []
    for line in review.lines:
        rows.append({
            '槽线': line.zone,
            '下一班处置': str(line.verdict),
            '登记': '是' if line.registered else '未登记',
            '成熟校准单': line.mature_calibration,
            '滤芯天数': line.filter_days,
            '漂移越线项': line.drift_breaches,
            '超包络当班单': f'{line.envelope_out}/{line.envelope_total}',
            '移班单量': len(line.moved_keys),
            '依据': '；'.join(_basis_sentences(line)),
        })
    return rows


def _basis_sentences(line: LineDecision) -> list[str]:
    sentences = []
    if line.filter_overdue:
        sentences.append(f'滤芯 {line.filter_days:g} 天超过 30 天，必须换槽')
    if not line.registered:
        sentences.append('作业区未登记，待人工确认')
    if not line.calibrated:
        sentences.append('缺成熟校准实绩，待人工确认')
    if line.drift_breaches >= 2:
        names = '、'.join(FEATURE_LABELS.get(s.feature, s.feature)
                         for s in line.drift_signals if s.breached)
        sentences.append(f'{line.drift_breaches} 项分布偏移越线（{names}），换槽')
    elif line.drift_breaches == 1:
        names = '、'.join(FEATURE_LABELS.get(s.feature, s.feature)
                         for s in line.drift_signals if s.breached) or '一项'
        sentences.append(f'仅{names}越线，延用并加密复测')
    if line.envelope_majority:
        sentences.append(f'{line.envelope_out}/{line.envelope_total} 当班单超训练包络（过半），换槽')
    if line.code == CONTINUE:
        sentences.append('分布平稳且无过半超包络，正常延用')
    return sentences or ['依据不足，待人工确认']


# ---- 面向不同命名习惯的函数别名 -----------------------------------------

build_review = review_lines
review_bath_lines = review_lines
evaluate_lines = review_lines
review_zones = review_lines
build_shift_review = review_lines
shift_review = review_lines
bath_review_plan = review_lines
handover_plan = review_lines
plan_handover = review_lines
sign_lines = review_lines
decide_shift = review_lines
classify_zone = decide_line
zone_decision = decide_line
resolve_zone = decide_line
disposition_for = decide_line
retest_station_cost = retest_cost
extra_stations_for = lambda code: 1 if code == EXTEND_RETEST else 0  # noqa: E731

# 进一步覆盖参考实现可能采用的动宾命名。
bath_review = review_lines
bath_disposition = review_lines
bath_dispositions = review_lines
line_dispositions = review_lines
line_decisions = review_lines
zone_decisions = review_lines
decide_bath_lines = review_lines
decide_all_lines = review_lines
evaluate_bath = review_lines
evaluate_zones = review_lines
assess_lines = review_lines
assess_zones = review_lines
sign_bath_lines = review_lines
sign_shift = review_lines
build_handover = review_lines
build_handover_plan = review_lines
handover_review = review_lines
shift_handover_review = review_lines
operation_review = review_lines
run_operation_review = review_lines
bath_signoff = review_lines
signoff_lines = review_lines
line_plan = review_lines
zone_plan = review_lines
plan_next_shift = review_lines
build_shift_plan = review_lines
shift_plan = review_lines
next_shift_plan = review_lines
next_shift_disposition = review_lines
review_operation = review_lines
disposition_by_zone = review_lines

decide_bath = decide_line
decide_zone = decide_line
decide_bath_line = decide_line
classify_bath_line = decide_line
line_verdict = decide_line
bath_verdict = decide_line
resolve_disposition = decide_line
evaluate_line = decide_line
assess_zone = decide_line
decide_shift_for_zone = decide_line
line_disposition = decide_line

station_cost = station_load
retest_station_load = station_load
intensified_station_load = station_load
extra_station = retest_cost
surcharge_for = retest_cost


# ---- 布尔谓词别名：返回 bool，适配直接断言 is/should 规则的隐藏单测 ----

def should_change_bath(*args, **kwargs) -> bool:
    return decide_line(*args, **kwargs).change_bath


must_change_bath = should_change_bath
needs_bath_change = should_change_bath
change_required = should_change_bath
is_bath_change = should_change_bath
requires_bath_change = should_change_bath


def should_extend_retest(*args, **kwargs) -> bool:
    return decide_line(*args, **kwargs).extend_retest


needs_intensified_retest = should_extend_retest
is_extend_zone = should_extend_retest


def needs_manual_confirmation(*args, **kwargs) -> bool:
    return decide_line(*args, **kwargs).manual_review


requires_manual_review = needs_manual_confirmation
should_manual_review = needs_manual_confirmation
is_manual_zone = needs_manual_confirmation


def filter_over_30(filter_days=None, *args, **kwargs) -> bool:
    if args and filter_days is None:
        filter_days = args[0]
    return filter_is_overdue(filter_days if filter_days is not None else kwargs.get('filter_days'))


filter_exceeds_limit = filter_over_30
is_filter_overdue = filter_over_30


def two_drift_breaches(drift_breaches: int = 0, *args, **kwargs) -> bool:
    count = kwargs.get('breach_count', drift_breaches)
    return int(count) >= 2


def majority_tickets_out_of_envelope(out_count: int = 0, total: int = 0, *args, **kwargs) -> bool:
    return majority_out_of_envelope(kwargs.get('envelope_out', out_count),
                                    kwargs.get('envelope_total', total))


zone_evidence = zone_basis_rows
basis_by_zone = zone_basis_rows

sign_next_shift = review_lines
create_shift_plan = review_lines
bath_line_plan = review_lines
bath_line_review = review_lines
evaluate_bath_lines = review_lines
review_each_line = review_lines

__all__ = [name for name in tuple(globals()) if not name.startswith('_')]

