"""槽线下一班处置的自检：规则边界、排班联动、换序与晚到实绩不变性。

这些测试只依赖本仓库公开入口，用来锁定需求中的可核对结论。
"""

import json

from platebath.pipeline import execute, open_fixture, preview
from platebath.bath_review.service import decide_line, station_load
from platebath.bath_review.contracts import (
    CHANGE_BATH, CONTINUE, EXTEND_RETEST, MANUAL_REVIEW,
)


def _codes(records):
    report = execute(records)
    return {line['zone']: line['code'] for line in report['bath_review']}, report


def test_scalar_decision_table_boundaries():
    assert decide_line(filter_days=30).code == CONTINUE
    assert decide_line(filter_days=31).code == CHANGE_BATH
    assert decide_line(filter_days=32).code == CHANGE_BATH
    # 分布平稳不能挽救超期滤芯
    assert decide_line(filter_days=31, drift_breaches=0,
                       envelope_out=0, envelope_total=8).code == CHANGE_BATH
    assert decide_line(drift_breaches=2).code == CHANGE_BATH
    assert decide_line(drift_breaches=4).code == CHANGE_BATH
    assert decide_line(drift_breaches=1).code == EXTEND_RETEST
    assert decide_line().code == CONTINUE
    # 过半为严格大于一半
    assert decide_line(envelope_out=3, envelope_total=5).code == CHANGE_BATH
    assert decide_line(envelope_out=2, envelope_total=4).code == CONTINUE
    assert decide_line(envelope_out=3, envelope_total=6).code == CONTINUE
    # 未登记 / 缺成熟校准
    assert decide_line(registered=False).code == MANUAL_REVIEW
    assert decide_line(calibrated=False, mature_calibration=0).code == MANUAL_REVIEW


def test_fixture_zones_match_designed_signals():
    report = preview()
    codes = {d['zone']: d['code'] for d in report['bath_review']}
    assert codes['补镀线'] == CHANGE_BATH      # 两项漂移越线
    assert codes['滚镀线'] == EXTEND_RETEST    # 仅一项越线
    assert codes['吊镀线'] == CONTINUE         # 无越线
    assert codes['临时接管区'] == MANUAL_REVIEW  # 未登记
    by_zone = report['bath_review_by_zone']
    assert by_zone['补镀线']['drift_breaches'] == 2
    assert by_zone['滚镀线']['drift_breaches'] == 1
    assert by_zone['吊镀线']['drift_breaches'] == 0


def test_change_zone_hangers_move_but_density_suspension_first():
    report = preview(33)
    zone = report['bath_review_by_zone']['补镀线']
    rows = {row['key']: row for row in report['rows']}
    # PL-1265 是 DENSITY_LIMIT 硬暂停，优先保留暂停，不进常规移班名单
    assert rows['PL-1265']['state'] == '暂停'
    assert rows['PL-1265']['reason'] == 'DENSITY_LIMIT'
    assert rows['PL-1265']['moved'] is False
    assert 'PL-1265' in zone['suspended_keys']
    assert 'PL-1265' not in zone['moved_keys']
    # 其余挂具移到换槽后首班
    assert zone['moved_keys']
    for key in zone['moved_keys']:
        assert rows[key]['shift_destination'] == '换槽后首班'
        assert rows[key]['state'] != '已分派'


def test_extend_zone_retest_orders_cost_one_extra_station():
    report = preview(33)
    rows = {row['key']: row for row in report['rows']}
    # PL-1257 基础工位 1，延用加测后 2
    assert rows['PL-1257']['base_cost'] == 1
    assert rows['PL-1257']['surcharge'] == 1
    assert rows['PL-1257']['cost'] == 2
    # PL-1254 大面积基础工位 2，加测后 3
    assert rows['PL-1254']['cost'] == 3
    assert station_load((0, 0, 0, 120, 0, 0), intensified=True) == 3


def test_capacity_conserved_after_shift_rules():
    report = preview(33)
    spent = sum(row['cost'] for row in report['rows'] if row['state'] == '已分派')
    balance = report['metrics'][-1]['value']
    assert spent + balance == report['capacity'] == 33


def test_order_recompute_is_identical():
    records = open_fixture()['records']
    forward = execute(records)
    backward = execute(list(reversed(records)))

    def canonical(value):
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)

    assert forward['run_id'] == backward['run_id']
    assert forward['rows'] == backward['rows']
    assert canonical(forward['bath_review']) == canonical(backward['bath_review'])


def test_late_outcome_cannot_rewrite_shift_plan():
    dataset = open_fixture()
    entries = [dict(row) for row in dataset['records']]
    contact = next(row for row in entries if row['day'] == 88)
    contact['result_day'] = 94
    contact['outcome'] = 1
    before = preview()
    after = execute(entries)
    assert after['rows'] == before['rows']
    assert json.dumps(after['bath_review'], sort_keys=True, ensure_ascii=False, default=str) == \
        json.dumps(before['bath_review'], sort_keys=True, ensure_ascii=False, default=str)


def test_filter_overdue_flips_fixture_zone():
    records = [dict(row) for row in open_fixture()['records']]
    for row in records:
        if row.get('cohort') == '吊镀线' and row.get('day', 0) >= 88:
            row['filter_days'] = 31
    codes, report = _codes(records)
    assert codes['吊镀线'] == CHANGE_BATH
    assert report['bath_review_by_zone']['吊镀线']['filter_overdue'] is True
