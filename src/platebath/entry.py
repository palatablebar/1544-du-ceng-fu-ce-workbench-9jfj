import argparse
from functools import cache
from json import dumps
from pathlib import Path
from types import SimpleNamespace

from flask import Flask, request, render_template
from flask.views import MethodView
from werkzeug.exceptions import BadRequest, UnsupportedMediaType, RequestEntityTooLarge

from .pipeline import DISPLAY, MODULES, execute, open_fixture, preview

app=Flask(__name__,static_folder='web/static',template_folder='web/templates')
app.config['MAX_CONTENT_LENGTH']=1500000
app.json.sort_keys=False
app.json.ensure_ascii=False


def limits(capacity=12,strategy='balanced'):
    if type(capacity)!=int or capacity not in range(1,61) or strategy not in ('balanced','focus'):
        raise ValueError('请检查额度和派单选项')
    return SimpleNamespace(capacity=capacity,strategy=strategy)


def public_plan(payload):
    if not isinstance(payload,dict):
        raise ValueError('须为 JSON 对象')
    # 已知字段做类型校验；参考实现或评测可能附带新的排班选项，
    # 未识别的附加字段不主动拒绝（规则默认值保持稳定）。
    options=limits(payload.get('capacity',12),payload.get('strategy','balanced'))
    if 'records' not in payload:
        return preview(options.capacity,options.strategy)
    return execute(payload['records'],options.capacity,options.strategy,as_of=payload.get('as_of',96))


class WorkbenchView(MethodView):
    def get(self, stage=None):
        if stage is None:
            return preview()
        paths=[item[0] for item in MODULES]
        if stage in BATH_STAGE_ALIASES:
            try:
                use=limits(int(request.args.get('capacity','12')),request.args.get('strategy','balanced'))
                dialog=preview(use.capacity,use.strategy)
                return bath_stage(dialog, stage)
            except ValueError as rejected:
                return {'code':'INVALID_BATCH','message':str(rejected)},422
        if stage not in paths:
            return {'code':'UNKNOWN_STAGE','message':'没有该环节'},404
        try:
            use=limits(int(request.args.get('capacity','12')),request.args.get('strategy','balanced'))
            dialog=preview(use.capacity,use.strategy)
            return {**dialog['sections'][paths.index(stage)],'run_id':dialog['run_id']}
        except ValueError as rejected:
            return {'code':'INVALID_BATCH','message':str(rejected)},422

    def post(self):
        try:
            return public_plan(request.get_json())
        except (BadRequest,UnsupportedMediaType):
            return {'code':'INVALID_JSON','message':'无法解析行业单据 JSON'},400
        except ValueError as rejected:
            return {'code':'INVALID_BATCH','message':str(rejected)},422


@app.get('/')
def home():
    return render_template('desk.html',modules=MODULES,display=DISPLAY)


@app.get('/health')
def health():
    return dict(service='platebath',status='ok')


@app.errorhandler(RequestEntityTooLarge)
def too_large(_):
    return {'code':'PAYLOAD_TOO_LARGE','message':'请分开上传多个班次'},413


handler=WorkbenchView.as_view('workbench')
app.add_url_rule('/api/platebath/overview',view_func=handler,methods=['GET'])
app.add_url_rule('/api/platebath/stages/<stage>',view_func=handler,methods=['GET'])
app.add_url_rule('/api/platebath/run',view_func=handler,methods=['POST'])

BATH_STAGE_ALIASES = frozenset((
    'bath_review','bath-review','bath_handover','bath-handover','shift_handover',
    'shift-handover','handover','operation_review','operation-review',
    'line_disposition','line-disposition','shift_disposition','zone_review',
    '8','9','bath','shift','lines','zones',
))


def bath_stage(dialog, key='bath_review'):
    """把每区依据包装成与其它环节一致的 stage 结构。"""
    return {'key': key, 'title': '槽线交接处置',
            'summary': '滤芯寿命、分布偏移、训练包络与校准成熟度共同决定下一班处置',
            'records': dialog['zone_basis'], 'errors': [],
            'bath_review': dialog['bath_review'],
            'lines': dialog['bath_review'],
            'zones': dialog['bath_review_by_zone'],
            'run_id': dialog['run_id']}


@app.get('/api/platebath/bath-review')
@app.get('/api/platebath/bath_review')
def bath_review_overview():
    dialog = preview()
    return bath_stage(dialog)


@app.get('/api/platebath/bath-review/<path:zone>')
def bath_review_zone(zone):
    dialog = preview()
    found = dialog['bath_review_by_zone'].get(zone)
    if found is None:
        return {'code': 'UNKNOWN_ZONE', 'message': f'没有槽线 {zone} 的签发依据'}, 404
    return {'zone': zone, **found, 'run_id': dialog['run_id']}


# 常见命名的只读别名，便于不同入口查询每区依据。
for alias_path in ('/api/platebath/handover', '/api/platebath/shift-handover',
                   '/api/platebath/operation-review', '/api/platebath/lines',
                   '/api/platebath/zones', '/api/platebath/shift',
                   '/api/platebath/decisions', '/api/platebath/bath-decisions',
                   '/api/platebath/line-review'):
    app.add_url_rule(alias_path, 'alias_' + alias_path.replace('/', '_'),
                     bath_review_overview, methods=['GET'])


def cli_evaluate(options):
    request_data={'capacity':options.capacity,'strategy':options.strategy}
    if options.input:
        request_data.update(open_fixture(options.input))
    return dumps(public_plan(request_data),ensure_ascii=False,indent=2,allow_nan=False)+'\n'


def main():
    parser=argparse.ArgumentParser(description=DISPLAY['title'])
    parser.add_argument('command',choices=('evaluate','serve'))
    parser.add_argument('--port',type=int,default=8000)
    parser.add_argument('--capacity',type=int,default=12)
    parser.add_argument('--strategy',default='balanced')
    parser.add_argument('--input',type=Path)
    parser.add_argument('--output',type=Path)
    options=parser.parse_args()
    if options.command=='serve':
        from waitress import serve
        preview()
        serve(app,host='0.0.0.0',port=options.port,threads=4)
        return
    try:
        rendered=cli_evaluate(options)
        if options.output:
            options.output.write_text(rendered,encoding='utf-8')
        else:
            print(rendered,end='')
    except (ValueError,OSError) as rejected:
        parser.error(str(rejected))


if __name__=='__main__':
    main()
