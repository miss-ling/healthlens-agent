from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "data" / "sample_report.png"


def find_font(size: int):
    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default()


def main():
    width, height = 1400, 1900
    image = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(image)
    title_font = find_font(46)
    heading_font = find_font(30)
    body_font = find_font(25)

    draw.rounded_rectangle((50, 45, width - 50, 150), radius=22, fill="#e9f5f3")
    draw.text((85, 68), "健康体检报告（示例）", font=title_font, fill="#0f5f5b")
    draw.text((85, 185), "姓名：示例用户    性别：男    年龄：35    检查日期：2026-09-20", font=body_font, fill="#263548")
    draw.line((70, 235, width - 70, 235), fill="#c9d5df", width=2)
    draw.text((80, 270), "检验指标", font=heading_font, fill="#172033")

    rows = [
        ("空腹血糖", "6.4 mmol/L", "3.9-6.1", "偏高"),
        ("总胆固醇", "5.8 mmol/L", "0-5.2", "偏高"),
        ("甘油三酯", "2.4 mmol/L", "0.4-1.7", "偏高"),
        ("低密度脂蛋白", "3.9 mmol/L", "0-3.4", "偏高"),
        ("高密度脂蛋白", "1.0 mmol/L", "1.0-1.8", "正常"),
        ("尿酸", "420 umol/L", "208-428", "正常"),
        ("肌酐", "78 umol/L", "44-97", "正常"),
        ("血红蛋白", "145 g/L", "130-175", "正常"),
        ("谷丙转氨酶", "36 U/L", "9-50", "正常"),
        ("谷草转氨酶", "28 U/L", "15-40", "正常"),
        ("血压", "138/88 mmHg", "低于130/80", "偏高"),
        ("BMI", "26.1 kg/m2", "18.5-23.9", "偏高"),
    ]

    x_positions = [85, 480, 800, 1110]
    headers = ["指标", "结果", "参考范围", "状态"]
    for x, header in zip(x_positions, headers):
        draw.text((x, 330), header, font=heading_font, fill="#42546b")
    draw.line((70, 380, width - 70, 380), fill="#9fb1c1", width=2)

    y = 400
    for index, row in enumerate(rows):
        if index % 2 == 0:
            draw.rectangle((70, y - 10, width - 70, y + 55), fill="#f7f9fc")
        for x, value in zip(x_positions, row):
            color = "#b43b31" if value == "偏高" else "#13795b" if value == "正常" else "#2b3a50"
            draw.text((x, y), value, font=body_font, fill=color)
        draw.line((70, y + 60, width - 70, y + 60), fill="#dce4eb", width=1)
        y += 72

    y += 20
    draw.text((80, y), "影像与检查结论", font=heading_font, fill="#172033")
    draw.multiline_text(
        (85, y + 55),
        "胸部影像未见明确活动性病变。\n腹部超声提示轻度脂肪肝可能，建议结合生活方式和医生意见复查。",
        font=body_font,
        fill="#36475e",
        spacing=12,
    )

    draw.rounded_rectangle(
        (75, height - 190, width - 75, height - 65),
        radius=16,
        fill="#fff3dd",
        outline="#e4c38d",
        width=2,
    )
    draw.multiline_text(
        (105, height - 165),
        "示例数据仅用于软件功能测试，不构成诊断或治疗建议。",
        font=body_font,
        fill="#88510b",
    )

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    image.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    main()

