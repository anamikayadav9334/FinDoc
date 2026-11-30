"""Fake people, places, businesses and items. Everything here is invented.

Platform names are fictional look-alikes of the common layouts, never real branding.
"""

from __future__ import annotations

import random
import string
from dataclasses import dataclass
from decimal import Decimal

from backend.core.gstin import build_gstin

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Arjun", "Reyansh", "Kabir", "Rohan", "Ishaan", "Karthik",
    "Siddharth", "Ananya", "Diya", "Saanvi", "Ira", "Meera", "Kavya", "Priya", "Neha", "Pooja",
    "Riya", "Tanvi", "Nikhil", "Farhan", "Zoya", "Harpreet", "Gurpreet", "Lakshmi", "Suresh",
    "Deepa", "Manoj",
]  # fmt: skip
LAST_NAMES = [
    "Sharma", "Verma", "Iyer", "Nair", "Reddy", "Patel", "Shah", "Mehta", "Gupta", "Singh",
    "Kulkarni", "Deshpande", "Banerjee", "Chatterjee", "Das", "Khan", "Fernandes", "Menon",
    "Pillai", "Rao", "Joshi", "Agarwal", "Bose", "Gill",
]  # fmt: skip

# (city, state code, pincode prefix)
CITIES = [
    ("Bengaluru", "29", "560"), ("Mumbai", "27", "400"), ("Pune", "27", "411"),
    ("New Delhi", "07", "110"), ("Hyderabad", "36", "500"), ("Chennai", "33", "600"),
    ("Kolkata", "19", "700"), ("Ahmedabad", "24", "380"), ("Jaipur", "08", "302"),
    ("Kochi", "32", "682"), ("Lucknow", "09", "226"), ("Gurugram", "06", "122"),
]  # fmt: skip
STREETS = [
    "MG Road", "Residency Road", "Linking Road", "Park Street", "Anna Salai", "FC Road",
    "Banjara Hills Rd 12", "Sector 29", "Indiranagar 100 Ft Rd", "Koramangala 5th Block",
    "Salt Lake Sector V", "CG Road", "Civil Lines", "Marine Drive",
]  # fmt: skip

RESTAURANT_WORDS_A = [
    "Spice", "Tandoor", "Curry", "Dosa", "Biryani", "Masala", "Tiffin", "Chaat", "Wok",
    "Pizza", "Burger", "Kebab", "Thali", "Momo",
]  # fmt: skip
RESTAURANT_WORDS_B = [
    "House", "Junction", "Corner", "Kitchen", "Express", "Point", "Darbar", "Hub", "Story",
    "Co.", "Adda", "Bowl",
]  # fmt: skip

# (dish, min rupees, max rupees)
DISHES = [
    ("Paneer Butter Masala", 220, 340), ("Chicken Biryani", 240, 380), ("Veg Biryani", 180, 280),
    ("Masala Dosa", 90, 160), ("Idli Vada Combo", 80, 140), ("Dal Makhani", 200, 300),
    ("Butter Naan", 40, 70), ("Tandoori Roti", 25, 45), ("Chicken Tikka", 260, 380),
    ("Veg Hakka Noodles", 160, 240), ("Chilli Paneer", 220, 320), ("Margherita Pizza", 199, 399),
    ("Classic Veg Burger", 99, 179), ("Chicken Momos (8 pcs)", 140, 220), ("Gulab Jamun (2 pcs)", 60, 110),
    ("Masala Chai", 30, 60), ("Cold Coffee", 110, 180), ("Pav Bhaji", 130, 200),
    ("Chole Bhature", 140, 210), ("Mutton Rogan Josh", 340, 480), ("Fish Curry Meal", 260, 360),
    ("Rajma Chawal Bowl", 160, 230), ("Fresh Lime Soda", 70, 110),
]  # fmt: skip

COUPONS = ["SAVE50", "WELCOME100", "TRYNEW", "FEAST20", "WEEKEND75", "FLAT60", "HUNGRY40"]


@dataclass(frozen=True)
class CatalogueItem:
    description: str
    hsn: str
    unit: str
    min_rupees: int
    max_rupees: int
    gst_rate: Decimal
    fractional_qty: bool = False


# Rates use the 5% and 18% slabs only, which exist both before and after the
# 22 Sep 2025 rate rationalisation, so clean bills never trip `rate_history`.
CATALOGUE: dict[str, list[CatalogueItem]] = {
    "stationery": [
        CatalogueItem("A4 Copier Paper 75 GSM (ream)", "4802", "ream", 260, 340, Decimal(18)),
        CatalogueItem("Ball Pens (box of 50)", "9608", "box", 180, 260, Decimal(18)),
        CatalogueItem("Spiral Notebook 200 pages", "4820", "pcs", 55, 90, Decimal(18)),
        CatalogueItem("Toner Cartridge 12A Compatible", "8443", "pcs", 900, 1600, Decimal(18)),
    ],
    "grocery": [
        CatalogueItem("Basmati Rice", "1006", "kg", 85, 140, Decimal(5), True),
        CatalogueItem("Toor Dal", "0713", "kg", 120, 170, Decimal(5), True),
        CatalogueItem("Tea Leaves CTC", "0902", "kg", 280, 420, Decimal(5), True),
        CatalogueItem("Sugar M-30", "1701", "kg", 40, 52, Decimal(5), True),
    ],
    "electrical": [
        CatalogueItem("LED Bulb 9W", "8539", "pcs", 70, 130, Decimal(18)),
        CatalogueItem("Copper Wire 1.5 sq mm (90 m)", "8544", "roll", 1300, 1900, Decimal(18)),
        CatalogueItem("Modular Switch 6A", "8536", "pcs", 45, 90, Decimal(18)),
        CatalogueItem("Ceiling Fan 1200 mm", "8414", "pcs", 1700, 2900, Decimal(18)),
    ],
    "services": [
        CatalogueItem("Laptop Repair and Servicing", "998713", "job", 800, 3500, Decimal(18)),
        CatalogueItem("Accounting Software Subscription (1 month)", "997331", "month", 600, 1500, Decimal(18)),
        CatalogueItem("Housekeeping Services", "998533", "month", 6000, 14000, Decimal(18)),
    ],
    "textiles": [
        CatalogueItem("Cotton Uniform Shirt", "6205", "pcs", 350, 650, Decimal(5)),
        CatalogueItem("Cotton Bedsheet Double", "6302", "pcs", 450, 900, Decimal(5)),
        CatalogueItem("Hand Towel", "6302", "pcs", 90, 180, Decimal(5)),
    ],
}  # fmt: skip

VENDOR_WORDS = {
    "stationery": ["Paper Mart", "Office Needs", "Stationery World"],
    "grocery": ["Wholesale Grains", "Annapurna Traders", "Fresh Basket Supplies"],
    "electrical": ["Electricals", "Power Line Agencies", "Bright Switchgear"],
    "services": ["Tech Services", "Facility Solutions", "Ledger Systems"],
    "textiles": ["Handloom House", "Cotton Craft", "Weavers Depot"],
}
VENDOR_PREFIX = ["Shree", "Sai", "Om", "Laxmi", "Royal", "National", "Metro", "Galaxy", "Ganesh"]
VENDOR_SUFFIX = ["Pvt Ltd", "LLP", "& Co.", "Enterprises", "Traders"]

BUYER_BUSINESSES = [
    "Nimbus Design Studio", "Kiran Bakery", "Orchid Dental Clinic", "Bluefin Coworking",
    "Sunrise Tuition Centre", "Peacock Boutique", "Greenleaf Cafe", "Vertex Consulting",
]  # fmt: skip


@dataclass(frozen=True)
class Person:
    name: str
    phone: str
    email: str
    address: str
    upi: str
    city: str
    state_code: str


@dataclass(frozen=True)
class Business:
    name: str
    gstin: str
    address: str
    city: str
    state_code: str
    category: str = ""


def pan(rng: random.Random, entity_type: str, name: str) -> str:
    letters = "".join(rng.choices(string.ascii_uppercase, k=3))
    initial = next((c for c in name.upper() if c.isalpha()), "X")
    return f"{letters}{entity_type}{initial}{rng.randint(1000, 9999)}{rng.choice(string.ascii_uppercase)}"


def phone(rng: random.Random) -> str:
    return f"+91 {rng.choice('6789')}{rng.randint(1000, 9999)} {rng.randint(10000, 99999)}"


def address(rng: random.Random, city: tuple[str, str, str]) -> str:
    name, _state, pin = city
    return (
        f"{rng.randint(1, 450)}, {rng.choice(['Flat', 'House', 'Shop'])} "
        f"{rng.randint(1, 30)}{rng.choice('ABCD')}, {rng.choice(STREETS)}, {name} - "
        f"{pin}{rng.randint(1, 99):03d}"
    )


def person(rng: random.Random) -> Person:
    first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
    city = rng.choice(CITIES)
    handle = f"{first.lower()}.{last.lower()}{rng.randint(1, 99)}"
    return Person(
        name=f"{first} {last}",
        phone=phone(rng),
        email=f"{handle}@example.com",
        address=address(rng, city),
        upi=f"{first.lower()}{rng.randint(10, 999)}@okfakebank",
        city=city[0],
        state_code=city[1],
    )


def business(rng: random.Random, name: str, category: str = "", entity: str = "C") -> Business:
    city = rng.choice(CITIES)
    return Business(
        name=name,
        gstin=build_gstin(city[1], pan(rng, entity, name), rng.choice("123")),
        address=address(rng, city),
        city=city[0],
        state_code=city[1],
        category=category,
    )


def restaurant(rng: random.Random, city_state: str) -> Business:
    name = f"{rng.choice(RESTAURANT_WORDS_A)} {rng.choice(RESTAURANT_WORDS_B)}"
    b = business(rng, name, "restaurant", entity=rng.choice("FP"))
    # Keep restaurants in the customer's city state so the bill looks plausible.
    gstin = build_gstin(city_state, b.gstin[2:12], b.gstin[12])
    return Business(b.name, gstin, b.address, b.city, city_state, "restaurant")


def vendor(rng: random.Random) -> Business:
    category = rng.choice(sorted(CATALOGUE))
    name = f"{rng.choice(VENDOR_PREFIX)} {rng.choice(VENDOR_WORDS[category])} {rng.choice(VENDOR_SUFFIX)}"
    return business(rng, name, category)


def order_id(rng: random.Random, prefix: str) -> str:
    return f"{prefix}{rng.randint(10**9, 10**10 - 1)}"
