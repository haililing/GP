"""给用例补上标准登录前置步骤（每条用例现在跑在独立 context，没有登录态）。

背景
- Worker 自 2026-11-24 起按用例隔离：每条用例新建 context，浏览器不再共享登录态。
- 29–52 这批早期用例是「浏览器已经登录」的前提下写的，首步直接 OPEN 业务页，于是被重定向到 /login，
  断言全部落空。这个脚本把 6 步登录前置（OPEN /login → WAIT 按钮 → INPUT 账号 → INPUT 密码 →
  CLICK 登录 → WAIT 业务容器）插到最前面，已有登录步骤的用例会被跳过。

用法
  python scripts/prepend_login_steps.py 39 40 41 42 43 52
  python scripts/prepend_login_steps.py 39 40 --role manager --dry-run

角色与平台项目里的 secret 前缀对应：manager=设备管理员、member=教师、admin、lab_manager、
teacher、student、auditor、technician（见平台「项目 17 → 凭据」）。
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mvp2_client import Client  # noqa: E402

# 登录页元素（项目 17 的公共元素）：178 账号 / 179 密码 / 180 登录按钮 / 181 登录后容器
LOGIN_ELEMENTS = {'username': 178, 'password': 179, 'submit': 180, 'shell': 181}


def prologue(role):
    return [
        {'keyword_code': 'OPEN', 'element_id': None, 'params': {'path': '/login'}},
        {'keyword_code': 'WAIT', 'element_id': LOGIN_ELEMENTS['submit'], 'params': {'kind': 'visible'}},
        {'keyword_code': 'INPUT', 'element_id': LOGIN_ELEMENTS['username'],
         'params': {'value': {'secret_ref': f'{role}.username'}}},
        {'keyword_code': 'INPUT', 'element_id': LOGIN_ELEMENTS['password'],
         'params': {'value': {'secret_ref': f'{role}.password'}}},
        {'keyword_code': 'CLICK', 'element_id': LOGIN_ELEMENTS['submit'], 'params': {}},
        {'keyword_code': 'WAIT', 'element_id': LOGIN_ELEMENTS['shell'], 'params': {'kind': 'visible'}},
    ]


def build_steps(existing, role):
    steps = []
    for index, step in enumerate(prologue(role), 1):
        steps.append({'step_no': index, 'enabled': True, 'timeout_ms': None,
                      'precondition_state_id': None, 'expected_state_id': None, **step})
    for offset, step in enumerate(existing, len(steps) + 1):
        steps.append({
            'step_no': offset,
            'keyword_code': step['keyword_code'],
            'element_id': step['element_id'],
            'params': step['params'],
            'precondition_state_id': step.get('precondition_state_id'),
            'expected_state_id': step.get('expected_state_id'),
            'timeout_ms': step.get('timeout_ms'),
            'enabled': step.get('enabled', True),
        })
    return steps


def main():
    parser = argparse.ArgumentParser(description='给用例补标准登录前置步骤')
    parser.add_argument('case_ids', nargs='+', type=int)
    parser.add_argument('--role', default='manager', help='secret 前缀，默认 manager（设备管理员）')
    parser.add_argument('--dry-run', action='store_true', help='只打印计划，不写库')
    args = parser.parse_args()

    api = Client('admin')
    changed = skipped = 0
    for case_id in args.case_ids:
        payload = api.call('GET', f'/test-cases/{case_id}/steps')
        existing = payload['steps']
        if existing and existing[0].get('params', {}).get('path') == '/login':
            print(f'case {case_id}: 已有登录前置，跳过（{len(existing)} 步）')
            skipped += 1
            continue
        steps = build_steps(existing, args.role)
        print(f'case {case_id}: {len(existing)} -> {len(steps)} 步（role={args.role}）')
        if not args.dry_run:
            api.call('PUT', f'/test-cases/{case_id}/steps', {'steps': steps})
            changed += 1
    print(f'\n更新 {changed} 条，跳过 {skipped} 条' + ('（dry-run）' if args.dry_run else ''))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
