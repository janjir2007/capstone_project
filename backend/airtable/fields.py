"""The Airtable tables and fields the sync may touch (Airtable task 4). Nothing else is ever written.

IDs, not names: renaming a column in Airtable breaks nothing. ``--check`` (sync.py) compares this file with the
real base. Table and field IDs open nothing without a token.
"""

from __future__ import annotations

from dataclasses import dataclass

TEXT, PHONE, SELECT, NUMBER, MONEY, DATE, CHECKBOX, LINK = (
    "text", "phone", "select", "number", "money", "date", "checkbox", "link")
AIRTABLE_TYPES = {TEXT: {"singleLineText", "multilineText"}, PHONE: {"phoneNumber"}, SELECT: {"singleSelect"},
                  NUMBER: {"number"}, MONEY: {"currency"}, DATE: {"date"}, CHECKBOX: {"checkbox"},
                  LINK: {"multipleRecordLinks"}}


@dataclass(frozen=True)
class Field:
    name: str  # as in Airtable, for the screen only
    type: str
    choices: tuple[str, ...] = ()  # choices the sync writes; they must exist


@dataclass(frozen=True)
class Table:
    id: str
    name: str
    key: str  # the field records are matched on
    fields: dict[str, Field]


# customer
C_KEY, C_PHONE, C_NAME = "fld13tC9ieCK1sL6u", "fldCfXB6AhXimV3xK", "fld9ozp8qAV9noj5u"
# truck
T_KEY, T_BROKEN, T_CUSTOMER, T_SOURCE = (
    "fldfUCh37UY2Wbx6w", "fld7QyXT7KnFbK78G", "fldTTM5FVhDW9QKVO", "fld15RWNj7m3P6ltm")
# service
S_KEY, S_APP_ID, S_DATE, S_VISIT, S_OIL, S_LITERS, S_KM = (
    "fldB8xhGgDFVrU5JZ", "fldEWTiXCD1Rj0tCe", "fldjguJVYMCntXuWY", "fldSLN9sL0fxX2ON9", "fldqlgZvaJEBgMwVe",
    "fldRw5PTAEfQWrVUd", "fld7kBPVQXJxq7IPE")
S_BROKEN, S_REPLACED, S_TOTAL, S_PAID, S_PAID_ON, S_TRACKED = (
    "fldvPB6OrDGWa3bxQ", "fld2nW2Rqz6SiD9hl", "fldc9XggP5AecdVqI", "fldIbUktexQl6dM9v", "fldasp4KbUl7Ifmnq",
    "fldKRa7zH1MwMNvoO")
S_PAYER, S_APPROVER, S_DRIVER, S_PHONE, S_TRUCK, S_CUSTOMER, S_COMPANY = (
    "fldGNOuh20gqziASP", "fldOQdWsOURWHxvAi", "fldHyedkgdj62040r", "fldILuvjf6gFjYSGp", "fldAsrWZ6WczhBDXI",
    "fldeBOWOTs7N7DIiA", "fldqpn75p6aMv1Gq2")
# sale
B_KEY, B_DATE, B_CUSTOMER, B_COMPANY, B_SERVICE, B_BUYER, B_SOURCE, B_WORK = (
    "fld1kv796WmY0vLjF", "fldzq4Rto2LJmjNnh", "fldMDhAk3wleWO2TF", "fldWN3acenwMKWBC6", "fldsNDXHdpOEVbYzx",
    "fldtFescSZ3wkAnBN", "fldzNnotR5PLrPgOL", "fldnwjt7kFBp4Otp2")
# goods
G_KEY, G_TYPE, G_DATE, G_PRODUCT, G_QUANTITY, G_UNIT, G_SERVICE, G_SALE, G_PRICE = (
    "fldDAdtw1QZhsgHHR", "fld53rWMoLVAyK98s", "fldolVHgr3QoGfMLV", "fld9bTe6S30a4GTD9", "fldy8uIMvsGF4UEW5",
    "fldccZNUE8ifvMhgW", "fld4loa1juSkfR8vl", "fldD9CZmWfWl94yu9", "fldtZJAyCYMIz7UcB")
# company, only read
K_NAME, K_REGISTER = "fldwtxBhfRGtDOEbZ", "fldL8o7eVDjj0zgrx"

APP, OLD = "Апп", "Өмнөх бүртгэл"
DRIVER_PAYS, COMPANY_PAYS = "Жолооч / эзэмшигч өөрөө", "Гэрээт компани"
END_USER, B2B = "Эцсийн хэрэглэгч", "Гэрээт компани (B2B)"
SERVICE_TYPE, LITRE, PIECE = "Үйлчилгээ", "л", "ш"

# The oil Tosly pours for each grade. Another grade gets no goods row and no «Тос»; it is listed.
OIL_PRODUCT = {"10W-40": "TOS-013", "15W-40": "TOS-015", "20W-50": "TOS-011"}

CUSTOMER_T, TRUCK_T, SERVICE_T, SALE_T, GOODS_T, COMPANY_T = "customer", "truck", "service", "sale", "goods", "company"
ORDER = (CUSTOMER_T, TRUCK_T, SERVICE_T, SALE_T, GOODS_T)  # each one links to the ones before it

PRODUCT_TABLE = "tbl6UyQCvwShEA4T4"  # Бүтээгдэхүүн, copied by products.py

TABLES: dict[str, Table] = {
    CUSTOMER_T: Table("tbldL2nomIifGnyal", "Харилцагч", C_KEY, {
        C_KEY: Field("Утасны түлхүүр", TEXT), C_PHONE: Field("Утас", PHONE), C_NAME: Field("Нэр", TEXT)}),
    TRUCK_T: Table("tbljpzSPoKPKqg91y", "Машин", T_KEY, {
        T_KEY: Field("Улсын дугаар", TEXT), T_BROKEN: Field("Спидометр ажиллахгүй", CHECKBOX),
        T_CUSTOMER: Field("Одоогийн харилцагч", LINK), T_SOURCE: Field("Эх сурвалж", SELECT, (APP,))}),
    SERVICE_T: Table("tblVoiy3BDa3mBbnd", "Үйлчилгээ", S_KEY, {
        S_KEY: Field("Үйлчилгээ", TEXT), S_APP_ID: Field("Апп ID", NUMBER), S_DATE: Field("Огноо", DATE),
        S_VISIT: Field("Хэд дэх үйлчилгээ", NUMBER), S_OIL: Field("Тос", SELECT, tuple(OIL_PRODUCT)),
        S_LITERS: Field("Литр", NUMBER), S_KM: Field("Гүйлт (км)", NUMBER),
        S_BROKEN: Field("Спидометр ажиллахгүй", CHECKBOX), S_REPLACED: Field("Тоолуур солисон", CHECKBOX),
        S_TOTAL: Field("Үнэ", MONEY), S_PAID: Field("Төлсөн дүн", MONEY), S_PAID_ON: Field("Төлсөн огноо", DATE),
        S_TRACKED: Field("Төлбөр хянах", CHECKBOX),
        S_PAYER: Field("Төлбөр хариуцагч", SELECT, (DRIVER_PAYS, COMPANY_PAYS)),
        S_APPROVER: Field("Компаниас баталсан хүн", TEXT), S_DRIVER: Field("Жолооч (тухайн үеийн)", TEXT),
        S_PHONE: Field("Утас (тухайн үеийн)", PHONE), S_TRUCK: Field("Машин", LINK),
        S_CUSTOMER: Field("Харилцагч", LINK), S_COMPANY: Field("Төлөх компани", LINK)}),
    SALE_T: Table("tblAYUhQ9e35Nh0mp", "Борлуулалт", B_KEY, {
        B_KEY: Field("Түлхүүр", TEXT), B_DATE: Field("Огноо", DATE), B_CUSTOMER: Field("Харилцагч", LINK),
        B_COMPANY: Field("Компани", LINK), B_SERVICE: Field("Үйлчилгээ", LINK),
        B_BUYER: Field("Худалдан авагчийн төрөл", SELECT, (END_USER, B2B)),
        B_SOURCE: Field("Эх сурвалж", SELECT, (APP,)), B_WORK: Field("Ажлын хөлс", MONEY)}),
    GOODS_T: Table("tbl2Q1OyfV7giWVlN", "Барааны хөдөлгөөн", G_KEY, {
        G_KEY: Field("Мөр", TEXT), G_TYPE: Field("Төрөл", SELECT, (SERVICE_TYPE,)), G_DATE: Field("Огноо", DATE),
        G_PRODUCT: Field("Бараа", LINK), G_QUANTITY: Field("Тоо хэмжээ", NUMBER),
        G_UNIT: Field("Нэгж", SELECT, (LITRE, PIECE)), G_SERVICE: Field("Үйлчилгээ", LINK),
        G_SALE: Field("Борлуулалт", LINK), G_PRICE: Field("Нэгж үнэ", MONEY)}),
    COMPANY_T: Table("tblaaB70ce51qegV6", "Компани", K_NAME, {
        K_NAME: Field("Компанийн нэр", TEXT), K_REGISTER: Field("Регистр", TEXT)}),
}

# The table every link must go to (--check).
LINKS = {T_CUSTOMER: TABLES[CUSTOMER_T].id, S_TRUCK: TABLES[TRUCK_T].id, S_CUSTOMER: TABLES[CUSTOMER_T].id,
         S_COMPANY: TABLES[COMPANY_T].id, B_CUSTOMER: TABLES[CUSTOMER_T].id, B_COMPANY: TABLES[COMPANY_T].id,
         B_SERVICE: TABLES[SERVICE_T].id, G_PRODUCT: PRODUCT_TABLE, G_SERVICE: TABLES[SERVICE_T].id,
         G_SALE: TABLES[SALE_T].id}
