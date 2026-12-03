"""
种子数据脚本：预设企业知识库数据
运行方式: python scripts/seed_data.py
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'backend'))

from sqlalchemy import select
from app.core.database import async_session_factory, init_db, engine, Base
from app.core.security import hash_password
from app.models.user import User, Tenant
from app.models.knowledge import KnowledgeBase, KnowledgeItem, DocumentChunk
from app.models.approval import ApprovalWorkflow, ApprovalRequest
from app.models.chat import ChatSession, ChatMessage, HotQuestion
from app.models.analytics import AuditLog
import uuid
from datetime import datetime, timezone


# 制造行业知识数据
MANUFACTURING_KNOWLEDGE = [
    {
        "title": "CNC数控机床日常维护规程",
        "content_type": "document",
        "file_type": "txt",
        "content": """CNC数控机床日常维护规程

一、日常检查（每班次）
1. 检查主轴润滑油位，确保油位在正常范围内
2. 检查冷却液液位和浓度，浓度应保持在5%-8%
3. 检查气源压力，气压应保持在0.5-0.7MPa
4. 清洁工作台面和导轨防护罩
5. 检查刀具磨损情况，及时更换磨损刀具

二、周维护
1. 清洁主轴锥孔，使用专用清洁棒
2. 检查并清洁冷却液过滤网
3. 检查各轴导轨润滑情况
4. 检查电气柜散热风扇运转情况
5. 备份加工程序和参数

三、月维护
1. 检查主轴径向跳动，应≤0.005mm
2. 检查各轴反向间隙，超差需补偿
3. 更换冷却液
4. 清洁电气柜内部灰尘
5. 检查各限位开关和急停按钮功能

四、季维护
1. 检查主轴轴承温度和振动
2. 检查丝杠预紧力
3. 校准各轴定位精度
4. 检查液压系统管路和接头
5. 更换液压油过滤器

五、年维护
1. 全面检查主轴系统，必要时更换轴承
2. 检查丝杠和导轨磨损情况
3. 校准机床几何精度
4. 更换伺服电机编码器电池
5. 全面检查电气系统"""
    },
    {
        "title": "SMT贴片机操作规范",
        "content_type": "document",
        "file_type": "txt",
        "content": """SMT贴片机操作规范

一、开机前准备
1. 检查气压是否正常（0.5±0.05MPa）
2. 确认吸嘴清洁无堵塞
3. 检查供料器安装是否牢固
4. 确认PCB传输轨道宽度设置正确
5. 检查回流焊炉温度曲线设定

二、生产操作流程
1. 导入贴片程序，核对BOM清单
2. 安装供料器，确认物料编码正确
3. 执行首件试贴，检查贴装精度
4. 首件AOI检测通过后方可批量生产
5. 每2小时抽检一次贴装质量

三、品质控制标准
1. 贴装偏移量：QFP≤0.15mm，BGA≤0.10mm
2. 元件角度偏差：≤±1°
3. 抛料率：≤0.3%
4. 锡膏印刷厚度：120-150μm
5. 回流焊峰值温度：235-250℃

四、常见异常处理
1. 吸嘴堵塞：使用超声波清洗机清洗
2. 抛料率高：检查真空吸力，调整吸取高度
3. 贴装偏移：重新校准PCB基准点
4. 锡膏桥连：调整钢网开口尺寸和印刷参数
5. 元件立碑：优化回流焊升温速率"""
    },
    {
        "title": "注塑成型工艺参数标准",
        "content_type": "document",
        "file_type": "txt",
        "content": """注塑成型工艺参数标准

一、材料准备
1. 原料干燥：ABS 80℃/4h，PA66 120℃/6h，PC 120℃/4h
2. 色母添加比例：2%-4%
3. 回料使用比例：≤20%
4. 料筒清洗：换料时使用专用清洗料

二、成型参数范围
1. 料筒温度：
   - ABS：200-250℃
   - PA66：260-290℃
   - PC：270-310℃
   - PP：180-240℃
2. 模具温度：
   - ABS：50-80℃
   - PA66：80-120℃
   - PC：80-120℃
   - PP：20-60℃
3. 注射压力：80-140MPa
4. 保压压力：注射压力的60%-80%
5. 保压时间：壁厚×2秒/mm

三、常见缺陷及对策
1. 缩水：增加保压压力和时间，增大浇口
2. 飞边：降低注射压力，检查合模力
3. 熔接痕：提高模温，增加排气槽
4. 气泡：充分干燥原料，降低注射速度
5. 翘曲：优化冷却设计，均匀冷却

四、质量检验
1. 外观检查：无缩水、飞边、缺料、变色
2. 尺寸检查：关键尺寸公差±0.05mm
3. 重量检查：偏差≤±1%
4. 力学性能：每批次抽样拉伸测试
5. 热变形温度：按材料标准执行"""
    },
    {
        "title": "设备故障诊断与维修流程",
        "content_type": "document",
        "file_type": "txt",
        "content": """设备故障诊断与维修流程

一、故障响应
1. 操作工发现异常立即停机
2. 填写《设备故障报修单》
3. 通知设备维修部门
4. 悬挂"设备故障"警示牌
5. 隔离危险区域

二、故障诊断步骤
1. 询问操作工故障现象和发生过程
2. 查看设备报警信息和故障代码
3. 检查设备外观有无明显损坏
4. 使用万用表、示波器等工具检测
5. 查阅设备维修手册和故障树

三、常见故障类型
1. 电气故障（占比35%）
   - 传感器信号异常
   - 继电器/接触器失效
   - PLC程序错误
   - 线路断路/短路
2. 机械故障（占比30%）
   - 轴承磨损/损坏
   - 导轨间隙过大
   - 丝杠精度下降
   - 皮带松动/断裂
3. 液压/气动故障（占比20%）
   - 电磁阀卡滞
   - 油缸/气缸泄漏
   - 管路堵塞
   - 压力不稳定
4. 其他故障（占比15%）
   - 软件故障
   - 环境因素
   - 人为操作失误

四、维修实施
1. 制定维修方案和安全措施
2. 准备所需备件和工具
3. 执行维修作业（LOTO上锁挂牌）
4. 维修后试运行和验证
5. 填写维修记录和更新设备档案

五、预防措施
1. 建立设备点检制度
2. 定期更换易损件
3. 开展预防性维护
4. 建立备件库存管理
5. 培训操作人员技能"""
    },
    {
        "title": "制造业安全生产规范",
        "content_type": "document",
        "file_type": "txt",
        "content": """制造业安全生产规范

一、个人防护用品（PPE）
1. 安全帽：进入生产区域必须佩戴
2. 防护眼镜：操作机床、焊接时佩戴
3. 防护手套：搬运物料、接触化学品时使用
4. 安全鞋：防砸防滑，鞋头承重≥200J
5. 防护耳塞：噪声≥85dB区域必须佩戴

二、机械设备安全
1. 防护罩：所有旋转部件必须有防护罩
2. 急停按钮：每台设备配备红色急停按钮
3. 联锁装置：防护门开启时设备自动停止
4. LOTO程序：维修保养时执行上锁挂牌
5. 定期检测：安全装置每季度检测一次

三、危险化学品管理
1. 分类存放：氧化剂与还原剂分开存放
2. MSDS：每种化学品必须有安全数据表
3. 通风系统：化学品使用区域保持通风
4. 泄漏应急：配备泄漏应急处理包
5. 废弃物处理：按环保要求分类处置

四、消防安全
1. 灭火器：每50㎡配置一具ABC干粉灭火器
2. 消防通道：保持畅通，宽度≥1.2m
3. 疏散指示：应急照明和疏散标志完好
4. 消防演练：每半年组织一次
5. 易燃物管理：远离热源，限量存放

五、电气安全
1. 配电箱：保持关闭，非专业人员禁开
2. 接地保护：所有设备可靠接地
3. 线路检查：每月检查一次电气线路
4. 防水防潮：电气设备避免接触水源
5. 静电防护：电子车间配备防静电设施"""
    },
]


def create_approval_workflow_data():
    """审批工作流预设数据（按密级档位分两级/三级，名称关键字与 approval.py 的
    _select_workflow_by_classification 匹配约定一致）"""
    return [
        # 高密档（confidential/secret）→ 三级审批
        {
            "name": "知识条目审批流程-高密三级",
            "steps": [
                {"step": 1, "name": "自动审核", "type": "auto"},
                {"step": 2, "name": "知识管理员初审", "type": "manual", "role": "knowledge_manager"},
                {"step": 3, "name": "部门主管复审", "type": "manual", "role": "approver"},
            ],
            "auto_rules": {
                "min_content_length": 50,
                "require_title": True,
                "sensitive_word_check": True,
            },
        },
        # 非高密档（public/internal）→ 两级审批（注意 name 避免含 "高密" 子串）
        {
            "name": "知识条目审批流程-普通两级",
            "steps": [
                {"step": 1, "name": "自动审核", "type": "auto"},
                {"step": 2, "name": "知识库管理员审核", "type": "manual", "role": "knowledge_manager"},
            ],
            "auto_rules": {
                "min_content_length": 50,
                "require_title": True,
                "sensitive_word_check": True,
            },
        },
    ]


async def ensure_classified_workflows():
    """增量补齐密级分档审批工作流（幂等，独立于 admin 是否存在）。

    新部署的 seed_data 已含两套 workflow；对存量数据（admin 已存在导致 seed 早退）
    也保证补上，使审批级数按密级区分可用（spec Task 6 配套）。
    按 name 查重，已存在则跳过。
    """
    async with async_session_factory() as db:
        ten = (await db.execute(select(Tenant))).scalars().first()
        tenant_id = ten.id if ten else uuid.uuid4()
        for spec in create_approval_workflow_data():
            exists = (await db.execute(
                select(ApprovalWorkflow.id).where(ApprovalWorkflow.name == spec["name"])
            )).scalar_one_or_none()
            if exists:
                continue
            db.add(ApprovalWorkflow(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                name=spec["name"],
                steps=[dict(s) for s in spec["steps"]],
                auto_rules=dict(spec.get("auto_rules") or {}),
                status="active",
            ))
            print(f"  补充分级工作流: {spec['name']}")
        await db.commit()


async def seed_data():
    print("开始初始化种子数据...")

    # 幂等增量：无论是否首次初始化，都确保密级分档工作流存在（不依赖 admin）
    await ensure_classified_workflows()

    async with async_session_factory() as db:
        # 检查是否已初始化
        result = await db.execute(select(User).where(User.username == "admin"))
        if result.scalar_one_or_none():
            print("种子数据已存在，跳过初始化")
            return

        tenant_id = uuid.uuid4()
        admin_id = uuid.uuid4()
        kb_id = uuid.uuid4()
        workflow_id = uuid.uuid4()

        # 1. 创建租户
        tenant = Tenant(
            id=tenant_id,
            name="默认租户",
            code="default",
            config={"language": "zh-CN", "timezone": "Asia/Shanghai"},
            status="active",
        )
        db.add(tenant)
        print("  创建租户: 默认租户")

        # 2. 创建管理员用户
        admin = User(
            id=admin_id,
            tenant_id=tenant_id,
            username="admin",
            employee_no="admin",
            display_name="系统管理员",
            email="admin@manufacturing.com",
            hashed_password=hash_password("admin123"),
            role="super_admin",
            status="active",
        )
        db.add(admin)
        print("  创建管理员: admin / admin123")

        # 创建测试用户
        test_users_data = [
            {"username": "z00001", "employee_no": "z00001", "display_name": "张三", "role": "knowledge_manager", "email": "zhangsan@manufacturing.com"},
            {"username": "z00002", "employee_no": "z00002", "display_name": "李四", "role": "approver", "email": "lisi@manufacturing.com"},
            {"username": "z00003", "employee_no": "z00003", "display_name": "王五", "role": "editor", "email": "wangwu@manufacturing.com"},
        ]

        test_user_ids = []
        for user_data in test_users_data:
            existing = await db.execute(select(User).where(User.username == user_data["username"]))
            if existing.scalar_one_or_none():
                test_user_ids.append((await db.execute(select(User).where(User.username == user_data["username"]))).scalar_one().id)
                continue

            test_user = User(
                tenant_id=tenant.id,
                username=user_data["username"],
                employee_no=user_data["employee_no"],
                display_name=user_data["display_name"],
                email=user_data["email"],
                hashed_password=hash_password("123456"),
                role=user_data["role"],
                status="active",
            )
            db.add(test_user)
            await db.flush()
            test_user_ids.append(test_user.id)

        print(f"测试用户: {len(test_user_ids)} 个 (z00001/z00002/z00003, 密码: 123456)")

        # 3. 创建知识库
        kb = KnowledgeBase(
            id=kb_id,
            tenant_id=tenant_id,
            name="数控机床维护知识库",
            description="包含CNC机床维护、SMT贴片操作、注塑成型、设备故障诊断、安全生产等制造业核心知识",
            category="technical_spec",
            chunk_strategy="technical_spec",
            embedding_model="BGE-M3",
            status="active",
            doc_count=0,
            chunk_count=0,
            created_by=admin_id,
        )
        db.add(kb)
        print("  创建知识库: 数控机床维护知识库")

        # 4. 创建知识条目和切片
        for i, data in enumerate(MANUFACTURING_KNOWLEDGE):
            item_id = uuid.uuid4()
            item = KnowledgeItem(
                id=item_id,
                kb_id=kb_id,
                title=data["title"],
                content=data["content"],
                content_type=data["content_type"],
                file_type=data["file_type"],
                file_size=len(data["content"].encode("utf-8")),
                tags=["制造业", "设备维护", "操作规程"],
                extra_meta={"author": "企业知识库", "source": "内部文档"},
                status="approved",
                version=1,
                created_by=admin_id,
            )
            db.add(item)

            # 切片（按段落分）
            paragraphs = data["content"].split("\n\n")
            chunk_index = 0
            for para in paragraphs:
                para = para.strip()
                if len(para) > 30:
                    chunk = DocumentChunk(
                        knowledge_id=item_id,
                        chunk_index=chunk_index,
                        content=para,
                        token_count=len(para),
                        chunk_meta={"title": data["title"]},
                    )
                    db.add(chunk)
                    chunk_index += 1

            kb.doc_count = (kb.doc_count or 0) + 1
            kb.chunk_count = (kb.chunk_count or 0) + chunk_index
            print(f"  创建知识条目: {data['title']} (切片: {chunk_index}个)")

        # 5. 创建审批工作流（多套，每条给独立 id；第一条沿用 workflow_id 供后续审批请求引用）
        for idx, wf_data in enumerate(create_approval_workflow_data()):
            # 为 manual 步骤动态填充 approver_ids（引用已创建用户 id；应用层仍可按 role 兜底）
            steps = [dict(s) for s in wf_data["steps"]]
            for step in steps:
                if step.get("type") == "manual" and step.get("role"):
                    role_result = await db.execute(
                        select(User).where(User.role == step["role"], User.status == "active")
                    )
                    role_users = role_result.scalars().all()
                    step["approver_ids"] = [str(u.id) for u in role_users]

            wf_id = workflow_id if idx == 0 else uuid.uuid4()
            workflow = ApprovalWorkflow(
                id=wf_id,
                tenant_id=tenant_id,
                name=wf_data["name"],
                steps=steps,
                auto_rules=wf_data["auto_rules"],
                status="active",
            )
            db.add(workflow)
        print("  创建审批工作流: 高密三级 / 普通两级")

        # 6. 创建审批请求（将第一条知识条目提交审批）
        result = await db.execute(select(KnowledgeItem).limit(1).order_by(KnowledgeItem.created_at))
        first_item = result.scalar_one_or_none()
        if first_item:
            approval_req = ApprovalRequest(
                workflow_id=workflow_id,
                knowledge_id=first_item.id,
                submitter_id=test_user_ids[0] if test_user_ids else admin_id,
                status="pending",
                current_step=0,
                auto_check_result={"passed": True, "issues": [], "warnings": [], "score": 1.0},
            )
            db.add(approval_req)
            print("  创建审批请求: 1条待审批")

        # 创建热门问题
        hot_questions_data = [
            {"question": "CNC数控机床日常维护要点有哪些？", "category": "设备维护", "sort_order": 0, "role_scope": []},
            {"question": "SMT贴片机常见故障如何排查？", "category": "故障诊断", "sort_order": 1, "role_scope": []},
            {"question": "注塑成型工艺参数如何设置？", "category": "工艺参数", "sort_order": 2, "role_scope": []},
            {"question": "设备故障诊断的标准流程是什么？", "category": "故障诊断", "sort_order": 3, "role_scope": []},
            {"question": "制造业安全生产规范有哪些要求？", "category": "安全管理", "sort_order": 4, "role_scope": []},
            {"question": "如何提高生产线效率？", "category": "生产优化", "sort_order": 5, "role_scope": []},
        ]

        for hq_data in hot_questions_data:
            hq = HotQuestion(
                tenant_id=tenant.id,
                question=hq_data["question"],
                category=hq_data["category"],
                sort_order=hq_data["sort_order"],
                role_scope=hq_data["role_scope"],
                status="active",
            )
            db.add(hq)

        await db.flush()
        print(f"热门问题: {len(hot_questions_data)} 条")

        await db.commit()
        print("\n种子数据初始化完成！")
        print(f"  管理员: admin / admin123")
        print(f"  测试用户: z00001 / z00002 / z00003 (密码: 123456)")
        print(f"  知识库: {kb.name}")
        print(f"  知识条目: {len(MANUFACTURING_KNOWLEDGE)} 条")
        print(f"  审批工作流: 1 条")
        print(f"  审批请求: 1 条")


async def main():
    # 初始化数据库表
    print("创建数据库表...")
    from app.core.config import settings
    print(f"  数据库: {settings.DATABASE_URL}")
    await init_db()

    # 运行种子数据
    await seed_data()

    # 关闭引擎
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())