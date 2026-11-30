"""数据源共用的文本规则：标题 → 类目，标题 → 标签。

两个用途：
1. 不同来源的标题风格不同，但“看到这几个词就归到这类”的规则是通用的；
2. 规则集中在一处，加一个类目只改这里，不会出现三个来源各写一份的情况。

规则按顺序匹配，先命中先返回。所以更具体的类目要排在更笼统的前面：
“亲子音乐会”归亲子，“交响音乐会”归音乐会，“音乐会”不能再被“音乐”抢走。
"""

from __future__ import annotations

CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("亲子", ("亲子", "儿童", "少儿", "宝宝", "家庭")),
    ("儿童剧", ("儿童剧", "亲子剧", "偶剧", "绘本剧")),
    ("展览", ("展览", "书画", "摄影展", "雕塑", "艺术展", "画展")),
    ("讲座", ("讲座", "讲坛", "沙龙", "分享会", "对话", "论坛", "读书会")),
    ("音乐会", ("音乐会", "交响", "室内乐", "独奏", "合唱", "民乐")),
    ("音乐剧", ("音乐剧", "歌剧", "歌舞剧")),
    ("戏剧", ("戏曲", "粤剧", "京剧", "木偶")),
    ("话剧", ("话剧", "舞台剧", "戏剧", "喜剧", "沉浸式")),
    ("脱口秀", ("脱口秀", "相声", "开放麦")),
    ("舞蹈", ("舞蹈", "芭蕾", "舞剧")),
    ("演唱会", ("演唱会", "巡演", "巡回")),
    ("电影", ("电影", "观影", "放映", "影展")),
    ("体育", ("赛事", "篮球", "足球", "马拉松", "羽毛球", "主场")),
    ("市集", ("市集", "集市", "庙会", "夜市", "墟")),
    ("音乐", ("音乐", "演奏", "乐队", "钢琴", "吉他", "爵士", "摇滚", "民谣")),
    ("阅读", ("阅读", "读书", "绘本", "书香")),
    ("手作", ("手工", "手作", "非遗", "剪纸", "插花", "陶艺", "漆")),
    ("科学", ("科学", "科普", "编程", "机器人", "实验")),
)

DEFAULT_CATEGORY = "文化活动"


def category_for(title: str) -> str:
    """按关键词给标题归类，认不出来就归到默认类目。"""
    for category, keywords in CATEGORY_RULES:
        if any(keyword in title for keyword in keywords):
            return category
    return DEFAULT_CATEGORY


def tags_for(
    title: str,
    category: str,
    *,
    base: tuple[str, ...] = (),
    limit: int = 5,
) -> tuple[str, ...]:
    """类目 + 来源固定标签 + 标题里命中的关键词，去重后截断。

    顺序有意义：调用方一般把第一个标签当作主标签展示。
    """
    tags: list[str] = []
    for tag in (category, *base):
        if tag and tag not in tags:
            tags.append(tag)

    for _, keywords in CATEGORY_RULES:
        for keyword in keywords:
            if keyword in title and keyword not in tags:
                tags.append(keyword)
                break

    return tuple(tags[:limit])
