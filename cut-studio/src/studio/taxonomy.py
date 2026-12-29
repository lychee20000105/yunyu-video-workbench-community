"""Seed terms for the eight production domains and semantic editing cues."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from sqlite3 import Connection

    from .db import Database


@dataclass(frozen=True)
class Seed:
    name: str
    aliases: tuple[str, ...]


DOMAIN_LABELS = {
    "wedding_story": "婚礼全天",
    "bts_grit": "拍摄幕后",
    "learning_trip": "外出学习",
    "studio_team": "工作室与团队",
    "client_service": "接待与交付",
    "social_proof": "好评与收单",
    "multi_shoot": "多元拍摄",
    "lifestyle_mood": "生活与空镜",
}

_TERMS = {
    "wedding_story": """
凌晨出发｜天没亮出门｜凌晨四点半｜摸黑出发
装车赶路｜器材装车｜把设备搬上车
新娘晨袍｜晨袍时刻｜晨起梳妆
早妆造型｜新娘化妆｜清晨上妆
新郎准备｜新郎更衣｜新郎打领带
接亲堵门｜伴娘堵门｜闯关接新娘
寻找婚鞋｜找婚鞋｜藏婚鞋游戏
献手捧花｜递上捧花｜送新娘花束
出阁告别｜新娘离家｜拜别父母
敬茶改口｜跪地敬茶｜叫爸妈喝茶
亲友落泪｜偷偷抹泪｜感动流泪
婚车车队｜迎亲车队｜婚车出发
草坪外景｜草地取景｜草坪合照
街头婚纱｜街拍婚纱｜街景外拍
新人走位｜新人相向而行｜排练进场
婚礼全家福｜婚礼家族合影｜父母新人合照
仪式入场｜婚礼登场｜新人走红毯
父女交接｜父亲挽臂｜将新娘交给新郎
婚礼誓言｜念誓词｜仪式告白
交换戒指｜互戴戒指｜给彼此戴戒指
拥吻礼成｜新人接吻｜亲吻新娘
晚宴敬酒｜逐桌敬酒｜婚宴举杯
晚宴烟花｜婚礼放烟花｜烟花收尾
深夜收工｜婚礼拍完了｜深夜打包设备
""",
    "bts_grit": """
摄影幕后｜摄影师工作花絮｜跟拍花絮
低机位贴地｜趴地取景｜俯身贴地拍
高机位爬梯｜梯子上拍｜爬梯子找机位
稳定器跟跑｜持云台追拍｜扛稳定器跑
回看监视器｜回放看屏｜查看刚拍画面
拍摄擦汗｜边拍边擦汗｜顺手抹汗
满头大汗｜汗水湿透｜衣服被汗打湿
疲惫休息｜累到不想动｜拍到没力气
瘫坐放空｜瘫坐休息｜坐地上缓一缓
蹲地吃饭｜吃盒饭｜就地扒两口
扛箱奔跑｜扛重箱狂奔｜拖着器材箱小跑
雨中拍摄｜冒雨坚持拍｜顶雨工作
烈日拍摄｜顶着暴晒｜热天户外工作
夜里布灯｜天黑后架灯｜夜拍打光
相机换电｜更换电池｜趁空换电池
临场换镜头｜更换镜头｜取下镜头再装
双机沟通｜对讲机沟通｜叫另一机位
快速补拍｜赶时间补镜头｜应急补镜
蹲点等光｜等阳光出来｜等待合适光线
雨具防护｜相机套雨罩｜给设备撑伞
手持试拍｜先试一条｜找拍摄角度
灯架加固｜压沙袋｜固定脚架
背包赶场｜背器材奔波｜提设备转场
调度现场｜叫大家站好｜现场指挥
""",
    "learning_trip": """
外出进修｜去外地学习｜去外地进修｜出差去学习｜学习摄影
拖行李箱｜拉着行李箱｜拎箱出门
赶高铁｜坐上高铁｜坐高铁去｜高铁出行｜高铁去
赶飞机｜去机场｜机场登机
车站等候｜候车厅等车｜检票口等候
乘车抵达｜抵达外地｜到站报到
大师班培训｜培训课堂｜参加大师课
讲师授课｜老师讲课｜台上分享
手写笔记｜认真记笔记｜边听边记
拍摄课件｜拍课件PPT｜用手机记录讲义
布光实操｜练习布光｜现场试灯练习
学员互拍｜同学互拍｜互相练习拍摄
同行交流｜与同行聊天｜摄影师交流
导师点评｜老师评片｜课堂点评作品
领取证书｜领结业证书｜颁发结业证明
进修合影｜学员集体照｜培训大合影
摄影展参观｜看摄影展｜逛摄影展览
行业论坛｜行业分享会｜参加摄影论坛
参观影棚｜同行影棚参观｜探访拍摄棚
课后复盘｜整理课堂笔记｜回顾学到的技巧
电脑练习｜上机练习｜现场修图练习
外地住宿｜进修住酒店｜课程前夜住宿
通勤签到｜扫签到码｜到教室签到
学习归途｜培训返程｜进修结束回家
""",
    "studio_team": """
工作室门头｜门店招牌｜门头外景
工作室内景｜店内环境｜工作室空间
器材墙｜器材展示架｜设备陈列柜
团队审片｜一起看样片｜团队围桌看片
团队开会｜员工开会｜工作室早会
员工团建｜部门聚餐｜团队活动
独自守店｜深夜守店｜店里只剩我
新镜头开箱｜开箱新器材｜拆新镜头盒子
设备保养｜给机器做维护｜擦相机镜头
机身陈列｜相机摆放｜机身整齐排放
展示样册｜相册展示区｜成品架摆拍
样片墙｜客户照片墙｜挂满作品的墙
会议白板｜写会议要点｜围着白板讨论
店内布景｜布置门店｜更换棚景
摄影棚空景｜影棚空镜｜没人的摄影区
开店迎客｜开门营业｜拉开店门
闭店锁门｜关灯锁门｜店面打烊
开业准备｜筹备新店｜布置新工作室
排班协作｜协调拍摄排期｜员工分工
工作交接｜交班说明｜团队交接清单
测试新器材｜刚买设备试拍｜器材上手测试
团队合影｜同事集体照｜工作室大合照
员工生日｜给同事庆生｜工作室生日会
店内绿植｜工作室绿植｜给店里盆栽浇水
""",
    "client_service": """
到店咨询｜客户到店｜到店了解套餐
喝茶聊方案｜给客户倒茶｜坐下来谈拍摄
看样册选风格｜翻看样册｜看示例照片
陪同试纱｜给新娘试婚纱｜客户试礼服
陪客户选片｜选照片留存｜一起逐张选片
讨论行程｜梳理拍摄流程｜确认拍摄日程
安排档期｜确认拍摄档期｜约定拍摄时间
制定拍摄清单｜列拍摄事项｜给客户发准备单
导卡备份｜双备份素材｜拷贝存储卡
筛选素材｜筛片挑照片｜素材打分挑选
深夜修图｜夜里精修｜熬夜调色
调整肤色｜肤色修片｜调肤色饱和度
剪辑时间线｜在时间线上剪｜后期剪辑界面
同步音视频｜对齐录音画面｜同步现场声音
初稿发审｜给客户发初版｜精剪初稿审阅
根据意见返修｜按反馈修改｜处理客户改片
导出成片｜渲染交付文件｜导出最终视频
相册排版｜设计相册内页｜排相册版面
白手套质检｜戴白手套检查｜翻看相册成品
相册打包｜包装成品册｜给相册装盒
快递发货｜贴快递单｜打包寄出
网盘交付｜发送交付链接｜网盘发成片
领取成品｜到店取相册｜客户上门取件
售后确认｜问收到没有｜交付后回访
""",
    "social_proof": """
客户好评｜客户喜欢｜顾客夸赞｜成片特别好看
微信好评截图｜微信客户好评长图｜感谢聊天截图
朋友圈夸赞｜朋友圈晒好评｜朋友转发夸奖
转介绍聊天｜客户介绍朋友｜老客户推荐新人
定金收款｜收定金｜定金到账｜已支付定金｜定金
尾款收款｜尾款到账｜补齐尾款
微信转账截图｜收款转账截图｜微信转账
支付成功截图｜收款成功页面｜订单已支付
档期排满｜档期表截图｜档期排满日历
私信爆满｜咨询私信截图｜消息列表爆满
获奖证书｜摄影获奖证书｜获奖牌匾
结业证书截图｜证书照片留档｜证书截图
修图对比卡｜修前修后对比｜修图前后对比卡
群聊好评｜客户群感谢｜群里夸成片
新客咨询截图｜顾客咨询聊天｜想约拍的私信
复购下单｜客户再次下单｜老客又约拍
订单签约｜签单成功｜签约页面截图
连收多单｜连收三单｜一天接了好几单
交付反馈｜看完作品的反馈｜成片评价
五星评分｜平台五星评价｜五颗星好评
客人主动分享｜客户自己发作品｜客人主动转发
客户感谢信｜客户给的感谢文字｜客户手写感谢卡
节日返图好评｜成品返图截图｜客户晒照片成品
客户点赞｜客户发来点赞｜好评表情回复
""",
    "multi_shoot": """
领证跟拍｜民政局登记拍摄｜结婚证跟拍
求婚现场｜求婚惊喜｜单膝求婚
订婚宴｜订亲宴｜拍订婚
情侣旅拍｜恋人外拍｜情侣旅行拍照
孕妇照｜孕照写真｜大肚照
亲子互动｜家庭亲子拍摄｜陪孩子拍照
周岁宴｜宝宝抓周｜一岁生日宴
棚拍全家福｜全家合照｜家庭大合影
肖像写真｜个人写真｜人物肖像照
职业形象照｜职场头像｜商务肖像
毕业照｜毕业纪念拍摄｜毕业集体照
校园纪实｜校园活动拍摄｜学校纪实
儿童生日｜小朋友生日会｜儿童生日派对
新生儿拍摄｜刚出生宝宝照｜新生宝宝写真
汉服写真｜古风外拍｜汉服人像
闺蜜写真｜闺蜜合照｜姐妹一起拍
纪念日拍摄｜周年纪念拍照｜结婚周年拍照
民宿空间拍摄｜民宿摄影｜民宿房型图
门店探访｜探店拍摄｜店铺体验拍摄
品牌人物访谈｜品牌人物采访｜创始人采访
产品静物｜产品棚拍｜商品细节拍摄
宠物摄影｜给猫狗拍照｜宠物写真
活动现场纪实｜活动跟拍｜会议活动摄影
城市旅拍｜城市漫步人像｜游客旅拍
""",
    "lifestyle_mood": """
日出延时｜太阳升起延时｜清晨地平线
日落晚霞｜落日余晖｜黄昏霞光
车窗掠景｜高铁窗外｜车窗外风景｜窗外的风景
窗台雨滴｜雨打玻璃｜窗上水珠
手冲咖啡｜手冲过程｜慢慢冲咖啡
倒茶特写｜茶汤流下｜把热茶倒进杯
敲键盘｜电脑打字｜手指敲击键盘
手写文字｜写字特写｜笔尖落在纸上
街景光影｜街头光斑｜街道影子
夜间街灯｜路灯夜景｜街头夜色
城市车流｜马路车流｜城市车辆经过
走路背影｜一个人走路｜人物渐行渐远
站台灯箱｜候车站灯箱｜地铁广告灯箱
路边树影｜树叶影子｜阳光穿过树叶
水面倒影｜水中映出影子｜水面反射
群山远景｜远处的山｜连绵山脉
窗前独处｜靠窗发呆｜安静看窗外
帐篷露营｜户外露营｜支帐篷
翻书画面｜手翻书页｜随手读书
厨房做饭｜灶台烹饪｜在家烧菜
餐桌食物｜餐盘近景｜桌上的饭菜
骑行掠过｜骑车经过｜自行车路拍
云层移动｜天空流云｜云朵延时
空街清晨｜无人街道｜清晨街道空镜
""",
}

TAXONOMY = {
    domain: tuple(Seed(name, tuple(aliases))
                  for row in content.strip().splitlines()
                  for name, *aliases in (row.split("｜"),))
    for domain, content in _TERMS.items()
}
_DOMAINS_BY_TAG = {
    seed.name: domain for domain, seeds in TAXONOMY.items() for seed in seeds
}


def _normal(text: str) -> str:
    return re.sub(r"[^\w]+|_", "", unicodedata.normalize("NFKC", text).casefold())


_SPELLINGS = {
    seed.name: tuple(_normal(word) for word in (seed.name, *seed.aliases))
    for seeds in TAXONOMY.values() for seed in seeds
}


_KEYWORD_TEMPLATES = {
    "生日": ("生日跟拍", "生日", "周岁", "周岁宴", "百日", "庆生", "寿宴"),
    "活动": ("活动拍摄", "活动", "开业", "周年庆", "庆典", "大赛", "发布会"),
}


def _domain_keywords(label: str, keywords: list[str] | None) -> list[str]:
    explicit = list(dict.fromkeys(word.strip() for word in (keywords or []) if word.strip()))
    if explicit:
        return explicit
    inferred = [word for theme, template in _KEYWORD_TEMPLATES.items() if theme in label for word in template]
    if inferred:
        return list(dict.fromkeys((*inferred, label)))
    root = re.sub(r"(?:跟拍|拍摄|类)+$", "", label).strip()
    return [label, root] if root and root != label else [label]


def _custom_domain_view(domain_id: str, label: str, keywords: list[str], tags: list[dict]) -> dict:
    return {"id": domain_id, "label": label, "builtin": False, "keywords": keywords, "tags": tags}


def read_custom_domains(conn: Connection) -> list[dict]:
    tags_by_domain: dict[str, list[dict]] = defaultdict(list)
    for row in conn.execute("""
        SELECT t.domain_group, t.name, t.aliases
        FROM custom_tags t JOIN custom_domains d ON d.id=t.domain_group
        ORDER BY t.name
    """):
        tags_by_domain[row["domain_group"]].append({"name": row["name"], "aliases": json.loads(row["aliases"])})
    domains = []
    for row in conn.execute("SELECT id, label, keywords_json FROM custom_domains ORDER BY sort_order, created_at, id"):
        label = row["label"]
        tags = tags_by_domain[row["id"]]
        if all(tag["name"] != label for tag in tags):
            tags.insert(0, {"name": label, "aliases": []})
        domains.append(_custom_domain_view(row["id"], label, json.loads(row["keywords_json"]), tags))
    return domains


def taxonomy_tree(db: Database | None = None) -> list[dict]:
    tree = [
        {
            "id": domain,
            "label": DOMAIN_LABELS[domain],
            "builtin": True,
            "keywords": [],
            "tags": [{"name": seed.name, "aliases": list(seed.aliases)} for seed in seeds],
        }
        for domain, seeds in TAXONOMY.items()
    ]
    if db is not None:
        with db.connect() as conn:
            tree.extend(read_custom_domains(conn))
    return tree


def create_domain(db: Database, label: str, keywords: list[str] | None = None) -> dict:
    label = label.strip()
    if not label:
        raise ValueError("大类名称不能为空。")
    keywords = _domain_keywords(label, keywords)
    domain_id = uuid4().hex
    with db.connect(write=True) as conn:
        result = conn.execute(
            """INSERT INTO custom_domains (id, label, keywords_json, created_at)
               VALUES (?, ?, ?, ?) ON CONFLICT(label) DO NOTHING""",
            (domain_id, label, json.dumps(keywords, ensure_ascii=False), datetime.now(timezone.utc).isoformat()),
        )
        if not result.rowcount:
            raise ValueError("同名自定义大类已存在。")
    return _custom_domain_view(domain_id, label, keywords, [{"name": label, "aliases": []}])


def delete_domain(db: Database, domain_id: str) -> bool:
    with db.connect(write=True) as conn:
        if not conn.execute("DELETE FROM custom_domains WHERE id=?", (domain_id,)).rowcount:
            return False
        conn.execute("UPDATE clips SET rule_domain=NULL WHERE rule_domain=?", (domain_id,))
        conn.execute("UPDATE clips SET domain_group=NULL WHERE domain_group=?", (domain_id,))
        conn.execute("UPDATE roots SET default_domain=NULL WHERE default_domain=?", (domain_id,))
        conn.execute("UPDATE root_rules SET domain_group=NULL WHERE domain_group=?", (domain_id,))
        conn.execute("UPDATE custom_tags SET domain_group=NULL WHERE domain_group=?", (domain_id,))
    return True


def match_custom_domain(text: str, custom_domains: list[dict]) -> dict | None:
    normalized = _normal(text)
    best, best_length = None, 0
    for domain in custom_domains:
        for keyword in domain["keywords"]:
            word = _normal(keyword)
            if len(word) > best_length and word in normalized:
                best, best_length = domain, len(word)
    return best


def domain_for(tag: str) -> str | None:
    return _DOMAINS_BY_TAG.get(tag)


def match_tags(*texts: str) -> list[str]:
    text = " ".join(_normal(part) for part in texts if part)
    scored = [
        (max(len(word) for word in spellings if word in text), name)
        for name, spellings in _SPELLINGS.items()
        if any(word in text for word in spellings)
    ]
    return [name for _, name in sorted(scored, key=lambda match: -match[0])]


_PROOF_SIGNALS = (
    "微信转账", "已支付定金", "尾款到账", "收款成功", "支付成功", "订单已支付",
    "好评截图", "客户聊天", "五星好评", "修图前后对比", "档期表截图", "聊天截图",
    "朋友圈截图", "私信截图", "获奖证书", "结业证书", "作品评价", "感谢卡",
    "成片特别好看", "谢谢摄影团队",
)


def infer_image_role(caption: str, ocr_text: str, open_tags: list[str]) -> str:
    text = " ".join(_normal(part) for part in (caption, ocr_text, *open_tags) if part)
    if any(signal in text for signal in _PROOF_SIGNALS):
        return "overlay_sticker"
    return "kenburns_photo"
