"""用测试人员维护 A 的答辩套件，并由平台 Worker 执行。"""

import argparse
import json
import secrets
import time

import create_worker_cases_p11 as archive

p8 = archive.p8
PROJECT_ID = p8.PROJECT_ID
ASSET_CLERK = archive.CLERK
SCHOOL_CLERK = archive.SCHOOL_CLERK
SUITE_CODE = "a_thesis"
DOCUMENT_CASE = "A-THESIS 设备技术资料新增、修改与删除"
CORE_CASES = (
    ("P5-01 ", "A-LOAN", "设备预约与借还",
     "学生从页面申请预约和借用，空用途提示必填且零新增。负责人从工作台审批，处理后对应待办消失。"
     "继续验证经办交出、学生确认及申请归还、负责人核验、设备占用和岗位权限。"),
    ("P6-01 ", "A-REPAIR", "报修与维修验收", "验证报修、指派、维修返工和独立验收，以及重复报修和角色拒绝。"),
)


def technical_elements():
    core = {"p11.tech.device", "p11.doc.table", "p11.doc.add", "p11.doc.form", "p11.doc.result"}
    page = archive.TECH_PAGE
    element = archive._element
    specs = [item for item in archive.ELEMENTS if item["key"] in core] + [
        element("thesis.doc.name", "资料名称输入框", "input",
                '[data-testid="device-document-name"] input', ["INPUT"], page=page),
        element("thesis.doc.save", "保存资料", "button",
                '[data-testid="phase2-document-save"]', ["CLICK"], page=page),
        element("thesis.doc.required", "名称必填提示", "text",
                '[data-testid="device-document-form"] .el-form-item__error', ["ASSERT"], page=page),
        {**element("thesis.doc.edit", "编辑该行资料", "button", "编辑", ["CLICK"], page=page),
         "locator_type": "text"},
        element("thesis.doc.delete", "删除该行资料", "button",
                '[data-testid="device-document-delete"] button', ["CLICK"], page=page),
        element("thesis.doc.confirm", "确认删除资料", "button",
                ".el-message-box__btns .el-button--primary", ["CLICK"], page=page),
    ]
    return archive.ensure_elements(archive.ensure_pages(), specs)


def document_steps(elements):
    mark = "AI_AUTO_TEST_CRUD_${CASE_RUN_ID}"
    name = mark + " 技术资料"
    edited = mark + " 已更新"
    builder = p8.Builder(mark, elements)
    builder.db_session = ASSET_CLERK
    section = "准备带标识的验收设备"
    builder.login(section, ASSET_CLERK)
    users = p8.runtime_users([archive.MANAGER])
    builder.pick(section, "select l.lab_id, c.dept_id from asset_lab l "
                 "join asset_college c on c.college_id = l.college_id and c.del_flag = '0' "
                 "join sys_user u on u.user_id = l.manager_user_id "
                 f"where l.del_flag = '0' and l.status = '0' and u.user_name = '{users[archive.MANAGER]}' "
                 "order by l.lab_id limit 1", ["LAB=lab_id", "DEPT=dept_id"])
    builder.login(section, SCHOOL_CLERK)
    builder.req(SCHOOL_CLERK, section, "POST", "/dev-api/asset/device/legacy-intake",
                '{"assetCode":"' + mark + '","deviceName":"' + mark + '","categoryId":1,'
                '"labId":${LAB},"departmentId":${DEPT},"location":"A-THESIS",'
                '"purchasePrice":1000,"statusReason":"IN_STOCK","sourceNote":"' + mark + '"}', "INTAKE")
    builder.ok(SCHOOL_CLERK, section, "/asset/device/legacy-intake", "POST")
    builder.pick(section, "select device_id from asset_device where asset_code = concat('AI_AUTO_TEST_CRUD_', :R)",
                 ["DEV=device_id"], ["R=CASE_RUN_ID"])
    active_documents = "select count(*) as n from asset_device_document where device_id = :D and del_flag = '0'"

    section = "查询设备档案与必填校验"
    archive.open_technical(builder, section, ASSET_CLERK, code=mark, name=mark)
    builder.click(section, ASSET_CLERK, "p11.doc.add")
    builder.wait(section, ASSET_CLERK, "p11.doc.form")
    builder.click(section, ASSET_CLERK, "thesis.doc.save")
    builder.assert_text(section, ASSET_CLERK, "thesis.doc.required", "请输入资料名称")
    builder.db(section, active_documents, ["n=0"], ["D=DEV"])

    section = "新增与修改"
    builder.input(section, ASSET_CLERK, "thesis.doc.name", name)
    builder.click(section, ASSET_CLERK, "thesis.doc.save")
    builder.assert_text(section, ASSET_CLERK, "p11.doc.result", "已保存：" + name)
    builder.assert_text(section, ASSET_CLERK, "p11.doc.table", name)
    builder.pick(section, "select document_id from asset_device_document "
                 "where device_id = :D and del_flag = '0'", ["DOC=document_id"], ["D=DEV"])
    builder.scope_css(section, ASSET_CLERK, f'.el-table__row:has-text("{name}")')
    builder.click(section, ASSET_CLERK, "thesis.doc.edit")
    builder.scope_main(section, ASSET_CLERK)
    builder.input(section, ASSET_CLERK, "thesis.doc.name", edited)
    builder.click(section, ASSET_CLERK, "thesis.doc.save")
    builder.assert_text(section, ASSET_CLERK, "p11.doc.result", "已保存（更新）：" + edited)
    builder.assert_text(section, ASSET_CLERK, "p11.doc.table", edited)
    builder.db(section, "select count(*) as n from asset_device_document where document_id = :DOC "
               "and device_id = :D and document_name = concat('AI_AUTO_TEST_CRUD_', :R, ' 已更新') "
               "and del_flag = '0'", ["n=1"], ["DOC=DOC", "D=DEV", "R=CASE_RUN_ID"])

    section = "删除本次测试资料"
    builder.scope_css(section, ASSET_CLERK, f'.el-table__row:has-text("{edited}")')
    builder.click(section, ASSET_CLERK, "thesis.doc.delete")
    builder.scope_main(section, ASSET_CLERK)
    builder.scope_css(section, ASSET_CLERK, '.el-message-box:has-text("确认删除资料")')
    builder.click(section, ASSET_CLERK, "thesis.doc.confirm")
    builder.scope_main(section, ASSET_CLERK)
    builder.db(section, active_documents, ["n=0"], ["D=DEV"])
    builder.db(section, "select count(*) as n from asset_device_document where document_id = :DOC "
               "and device_id = :D and del_flag = '2'", ["n=1"], ["DOC=DOC", "D=DEV"])
    builder.assert_text(section, ASSET_CLERK, "p11.doc.table", "暂无技术资料")
    return builder.steps


def upsert(path, key, fields, update_path):
    items = p8.call("GET", path)["items"]
    match = next((item for item in items if item.get(key) == fields[key]), None)
    if match is None:
        return p8.call("POST", path.split("?")[0], json=fields)["id"]
    if any(match.get(field) != value for field, value in fields.items()):
        p8.call("PATCH", update_path.format(id=match["id"]), json=fields)
    return match["id"]


def register():
    cases = p8.call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100")["items"]
    core = [next(item["id"] for item in cases if item["enabled"] and item["name"].startswith(prefix))
            for prefix, *_ in CORE_CASES]
    p8.ensure_identities(p8.resolve_credentials([ASSET_CLERK, SCHOOL_CLERK]))
    create = {"project_id": PROJECT_ID, "name": DOCUMENT_CASE, "enabled": True, "mutates": True,
              "description": "标识化夹具设备上的技术资料页面查询、空名称校验、新增、编辑与删除。"}
    doc_id = upsert(f"/test-cases?project_id={PROJECT_ID}&page_size=100", "name", create, "/test-cases/{id}")
    steps = document_steps(technical_elements())
    p8.put_steps(doc_id, steps)
    acceptance = [*CORE_CASES, ("", "A-UI-CRUD", "页面查询与表单增删改",
                                "验证登录、设备查询、空名称提示、技术资料新增、修改与删除。")]
    for (_, code, title, expectation), case_id in zip(acceptance, [*core, doc_id], strict=True):
        fields = {"code": code, "title": title, "domain": "开题报告验收",
                  "expect_ui": expectation, "priority": "P0", "enabled": True}
        rid = upsert(f"/projects/{PROJECT_ID}/requirements", "code", fields, "/requirements/{id}")
        p8.call("PUT", f"/requirements/{rid}/cases", json={"case_ids": [case_id]})
    sid = upsert(f"/projects/{PROJECT_ID}/suites?page_size=100", "code",
                 {"code": SUITE_CODE, "name": "答辩验收：借还、维修与档案表单", "enabled": True}, "/suites/{id}")
    p8.call("PUT", f"/suites/{sid}/cases", json={"case_ids": [*core, doc_id]})
    return sid, doc_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--submit", choices=["documents", "suite"])
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    suite_id, doc_id = register()
    print(f"Suite {suite_id}, document case {doc_id}")
    if args.submit:
        refs = {"suite_id": suite_id} if args.submit == "suite" else {"case_ids": [doc_id]}
        task = p8.call("POST", "/tasks", json={"project_id": PROJECT_ID, "repeat": args.repeat, **refs},
                       headers={"Idempotency-Key": secrets.token_hex(16)})
        task_id = task["id"]
        p8.do_submit(task_id)
        print(f"Submitted task {task_id}")
        outcome = p8.poll_task(task_id)
        summary = outcome["results"].get("summary")
        print(json.dumps(summary or {"error": "No authoritative result summary"}, ensure_ascii=False))
        succeeds = outcome["task"].get("status") == "COMPLETED" and (summary or {}).get("conclusion") == "PASS"
        released = check_release(task_id)
        raise SystemExit(0 if succeeds and released else 1)


def check_release(task_id, timeout=150):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with p8.platform_db() as connection, connection.cursor() as cursor:
            cursor.execute("select result, released_at from environment_lease where task_id = %s", (task_id,))
            leases = cursor.fetchall()
        if not leases:
            print("No environment was leased")
            return False
        if all(lease["released_at"] is not None for lease in leases):
            results = [lease["result"] for lease in leases]
            print(f"Environment release: {results}")
            return all(result == "OK" for result in results)
        time.sleep(1)
    print("Environment release timed out")
    return False


if __name__ == "__main__":
    main()
