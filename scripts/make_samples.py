"""Create the sample files. All data is invented, and the story in it is planted on purpose:

In March 2025 a faulty batch of the Aurora Kettle leaks. Its sales in the West region collapse, and
unhappy reviews mention leaking. In May, a promotion lifts Trail Bottle sales in online orders.
"""

import csv
import random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).parent.parent / "insightforge" / "samples"
PRODUCTS = {  # price, cost, average orders per day
    "Aurora Kettle": (60, 33, 4.0), "Breeze Fan": (45, 27, 2.6), "Trail Bottle": (22, 9, 4.5),
    "Lumen Lamp": (38, 21, 2.8), "Terra Mug": (14, 6, 5.0),
}  # fmt: skip
REGIONS = {"West": 0.34, "North": 0.26, "South": 0.22, "East": 0.18}
GOOD = {
    "Aurora Kettle": ["Boils fast and looks beautiful on the counter.", "Love this kettle, quiet and quick to heat."],
    "Breeze Fan": ["Keeps the bedroom cool and it is very quiet.", "Great fan, easy to set up in two minutes."],
    "Trail Bottle": ["Keeps water cold all day on long hikes.", "Perfect size for my bag and great value for money."],
    "Lumen Lamp": ["Lovely warm light, ideal for reading at night.", "Stylish design and simple to use every day."],
    "Terra Mug": ["Beautiful colour and nice to hold in the morning.", "Great mug, my whole family wanted one too."],
}
BAD = [
    "Delivery took two weeks and the tracking never updated.", "Too expensive for what you get, honestly.",
    "Support did not respond to my emails at all.", "The box arrived dented and badly wrapped.",
    "The instructions are confusing and setup took ages.",
]  # fmt: skip
LEAKS = [
    "The lid leaks boiling water every time I pour. Dangerous.", "Started leaking from the base after three days.",
    "Water is leaking all over my counter, clearly a defect.", "Leaks badly from the lid, I want a refund.",
    "Second kettle I tried and this one leaks from the lid too.",
]  # fmt: skip
POLICY = [
    "Customer policy handbook", "Refunds: customers may return any item within 45 days of delivery for a full refund. "
    "Faulty items can be returned within 12 months.", "Shipping: orders above 50 dollars ship free. Standard delivery "
    "takes 3 to 5 working days.", "Warranty: the Aurora Kettle and Breeze Fan carry a 2 year warranty. Other products "
    "carry a 1 year warranty.", "Targets: the revenue target for the second quarter of 2025 is 150,000 dollars.",
]  # fmt: skip
NOTICE = [
    "WAREHOUSE NOTICE",
    "Aurora Kettle batch K-217",
    "Lid seal fault confirmed 18 March 2025",
    "Do not ship. Hold 640 units.",
]


VISITORS = {"West": 4200, "North": 3100, "South": 2600, "East": 1900}


def _count(rng: random.Random, mean: float) -> int:
    whole = int(mean)
    return max(0, whole + (rng.random() < mean - whole) + rng.choice([-1, 0, 0, 1]))


def make_sales(rng: random.Random) -> list[list]:
    rows, day = [], date(2025, 1, 1)
    while day <= date(2025, 6, 30):
        for product, (price, cost, mean) in PRODUCTS.items():
            for _ in range(_count(rng, mean * (1.12 if day.weekday() >= 5 else 1))):
                region = rng.choices(list(REGIONS), REGIONS.values())[0]
                channel = rng.choices(["Online", "Store"], [0.6, 0.4])[0]
                if product == "Aurora Kettle" and region == "West" and day.month in (3, 4) and rng.random() < (
                    0.88 if day.month == 3 else 0.5
                ):  # fmt: skip
                    continue
                units = rng.choice([1, 1, 1, 2, 2, 3])
                if product == "Trail Bottle" and channel == "Online" and day.month == 5:
                    units += 3
                rows.append([day.isoformat(), product, region, channel, units, units * price, units * cost,
                             units * (price - cost)])  # fmt: skip
        day += timedelta(days=1)
    return [[f"ORD-{i:05d}", *row] for i, row in enumerate(rows, 1)]


def make_reviews(rng: random.Random) -> list[list]:
    rows, day = [], date(2025, 1, 2)
    while day <= date(2025, 6, 30):
        for _ in range(rng.choice([1, 1, 2, 2, 3])):
            product, region = rng.choice(list(PRODUCTS)), rng.choices(list(REGIONS), REGIONS.values())[0]
            if rng.random() < 0.16:
                rows.append([day.isoformat(), product, region, rng.choice([1, 2]), rng.choice(BAD)])
            else:
                rows.append([day.isoformat(), product, region, rng.choice([4, 5, 5]), rng.choice(GOOD[product])])
        if day.month == 3 and rng.random() < 0.8:
            rows.append([day.isoformat(), "Aurora Kettle", "West", rng.choice([1, 1, 2]), rng.choice(LEAKS)])
        day += timedelta(days=1)
    return rows


def write_csv(name: str, header: list[str], rows: list[list]) -> None:
    with open(OUT / name, "w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def make_chart(Image, ImageDraw, ImageFont):
    image = Image.new("RGB", (900, 520), "white")
    draw, big, small = ImageDraw.Draw(image), ImageFont.load_default(size=32), ImageFont.load_default(size=26)
    draw.text((40, 24), "Store visitors by region, June 2025", fill="black", font=big)
    for i, (region, count) in enumerate(VISITORS.items()):
        left, height = 90 + i * 200, count // 14
        draw.rectangle((left, 450 - height, left + 120, 450), fill="#257de0")
        draw.text((left + 60, 440 - height), str(count), fill="black", font=small, anchor="mb")
        draw.text((left + 60, 462), region, fill="black", font=small, anchor="mt")
    draw.line((60, 450, 860, 450), fill="black", width=2)
    return image


def main() -> None:
    import docx
    from PIL import Image, ImageDraw, ImageFont

    OUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    write_csv("sales.csv", ["order_id", "date", "product", "region", "channel", "units", "revenue", "cost", "profit"],
              make_sales(rng))  # fmt: skip
    write_csv("reviews.csv", ["date", "product", "region", "rating", "review"], make_reviews(rng))
    document = docx.Document()
    document.add_heading(POLICY[0])
    for paragraph in POLICY[1:]:
        document.add_paragraph(paragraph)
    document.save(OUT / "policy.docx")
    image = Image.new("RGB", (900, 330), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(NOTICE):
        draw.text((40, 30 + i * 70), line, fill="black", font=ImageFont.load_default(size=40))
    image.save(OUT / "warehouse_notice.png")
    make_chart(Image, ImageDraw, ImageFont).save(OUT / "store_visitors_chart.png")


if __name__ == "__main__":
    main()
