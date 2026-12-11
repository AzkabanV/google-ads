"""供模型选择的 LILYSILK 英文广告文案品类模板。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CopyTemplate:
    id: str
    category: str
    subcategory: str
    product: str
    direction: str

    @property
    def label(self) -> str:
        return f"{self.category} / {self.subcategory}"

    @property
    def offer(self) -> str:
        if self.category == "pillowcases":
            return "Get 50% off your second silk pillowcase with code Sleep50."
        return "Shop LILYSILK and get 20% off with code Silk20."


TEMPLATES = (
    CopyTemplate(
        "silk_shirts", "womenclothing", "衬衫", "LILYSILK Silk Shirts",
        "突出真丝天然光泽、亲肤柔滑、高级质感、简约设计和通勤百搭穿搭。",
    ),
    CopyTemplate(
        "cashmere_sweaters", "womenclothing", "毛衣", "LILYSILK Cashmere Sweaters",
        "突出羊绒天然柔软、轻盈保暖、细腻亲肤、高级质感、简约设计和秋冬通勤百搭穿搭。",
    ),
    CopyTemplate(
        "silk_wool_trousers", "womenclothing", "裤子", "LILYSILK Silk & Wool Trousers",
        "突出真丝天然光泽与柔滑亲肤、羊毛天然保暖与柔软舒适，以及优雅垂坠、精致剪裁、通勤休闲百搭穿搭。",
    ),
    CopyTemplate(
        "silk_wool_cashmere_skirts", "womenclothing", "半裙", "LILYSILK Silk, Wool & Cashmere Skirts",
        "突出真丝天然光泽、丝滑质感，以及羊毛羊绒柔软保暖、细腻亲肤、优雅垂坠和精致剪裁。"
        "强调简约高级设计，覆盖秋冬通勤、日常休闲和优雅出行。",
    ),
    CopyTemplate(
        "cashmere_wool_coats", "womenclothing", "外套", "LILYSILK Cashmere & Wool Coats",
        "突出羊绒羊毛天然柔软、轻盈保暖、细腻亲肤、高级面料质感、精致剪裁、简约优雅设计。"
        "强调修身廓形与经典款式，覆盖秋冬通勤、日常出行和优雅叠穿。",
    ),
    CopyTemplate(
        "silkairy", "womenclothing", "Silkairy", "LILYSILK Silkairy Activewear",
        "突出 Silkairy™ 空气般轻盈、丝感柔滑亲肤、透气舒适、柔软蓬松的空气感，"
        "强调轻盈无负担、灵活舒适、简约时尚设计和机洗便捷，适合轻运动、瑜伽、日常休闲及居家穿搭。",
    ),
    CopyTemplate(
        "silkcontour", "womenclothing", "SilkContour", "LILYSILK SilkContour Yoga & Activewear",
        "突出 SilkContour™ 丝感柔滑、柔软亲肤、轻盈透气和舒适包裹感。"
        "强调 Soft Contouring 无压塑形、不紧绷束缚、四向弹力自由伸展、持久柔软耐穿和便捷机洗，"
        "自然修饰身形，适合瑜伽、轻运动、健身、日常休闲及运动休闲穿搭。",
    ),
    CopyTemplate(
        "silkerry", "womenclothing", "Silkerry", "LILYSILK Silkerry Sweatshirts & Hoodies",
        "突出 Silkerry™ 融入真丝纤维、柔软亲肤、细腻丝感、舒适透气和轻盈体验，"
        "兼顾真丝的精致质感及卫衣的休闲舒适，强调简约设计、现代廓形和精致细节。"
        "涵盖运动卫衣、休闲套头衫和连帽卫衣，适合轻运动、日常通勤、居家休闲及运动休闲穿搭。",
    ),
    CopyTemplate(
        "menclothing", "menclothing", "男装", "LILYSILK Men's Collection",
        "突出男装真丝与羊绒等天然面料的柔软亲肤、透气舒适、天然光泽和高级质感，"
        "强调简约设计、精致剪裁、经典款式和现代优雅风格，涵盖日常休闲、商务通勤和精致社交。",
    ),
    CopyTemplate(
        "pillowcases", "pillowcases", "pillowcases", "LILYSILK Silk Pillowcases",
        "突出真丝天然光泽、柔滑亲肤、轻盈透气及奢华细腻触感，强调温和呵护肌肤与秀发、减少摩擦、"
        "舒适亲肤睡眠和精致卧室美学。突出高品质天然真丝和优雅简约设计，涵盖日常睡眠、美容护理、居家享受与精致礼赠。",
    ),
    CopyTemplate(
        "sleepwear", "Sleepwear", "Sleepwear", "LILYSILK Silk Sleepwear",
        "突出真丝天然光泽、柔滑亲肤、轻盈透气、细腻舒适与奢华质感。"
        "强调优雅设计、精致细节、宽松舒适剪裁和自在睡眠，涵盖真丝睡衣套装、睡裙及单件睡衣，"
        "适合居家放松、舒适睡眠、精致居家生活和浪漫礼赠。",
    ),
    CopyTemplate(
        "bedding", "Bedding", "Bedding", "LILYSILK Silk Bedding",
        "突出真丝天然光泽、柔滑亲肤、轻盈透气、细腻触感与奢华睡眠体验，"
        "强调天然真丝面料的舒适质感、精致工艺和优雅简约设计。涵盖真丝被套、床单、枕套及真丝床品四件套，"
        "突出提升卧室格调、打造舒适睡眠环境和高品质居家生活。",
    ),
)
TEMPLATES_BY_ID = {template.id: template for template in TEMPLATES}
