"""Streamlit pieces shared by the screens — DESIGN v5 (task T9: the mockup PDF).

Design: background #F6F7F9 (theme, .streamlit/config.toml), white cards (radius 18, soft
shadow, no borders), system font (5.6), weights 400/500/600 only, line-height 1.4, primary #1F4E9D only for
main actions and selected chips, one 480 px column, Mongolian only. CSS hooks onto Streamlit's
`st-key-<key>` classes: a container whose key starts with "card_" becomes a white card, "grp_" a
white card of tappable rows ("act_" rows, divided by thin lines).

Hand-off between screens: a screen stores a plain value in st.session_state
(REC_PENDING, CARD_ID, SEARCH_PENDING) and calls st.switch_page. The target
screen reads it at the top of its run. Widget keys are not written from another
screen, because Streamlit drops the state of widgets not drawn in the last run.
"""

import base64
import html
import io
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date
from typing import Any

import streamlit as st
from PIL import Image, UnidentifiedImageError  # pillow: installed with streamlit

from backend.common.input_checks import PHONE_WRONG, PRICE_NEEDED
from frontend import api_client, auth, filters, logic

# Folder is "views", NOT "pages": Streamlit auto-runs a folder named pages/
# in legacy mode, which skips app.py (sys.path setup and the login gate) when
# a page URL is opened directly.
HOME_PAGE = "views/home.py"
RECORD_PAGE = "views/record.py"
SEARCH_PAGE = "views/search.py"
CARD_PAGE = "views/card.py"
REMINDERS_PAGE = "views/reminders.py"
DASHBOARD_PAGE = "views/dashboard.py"

REC_PENDING = "rec_pending"        # {"identifier_type", "identifier", "card" | None}
REC_RESET = "rec_reset"            # True -> record screen starts at the camera step
CARD_ID = "card_id"                # vehicle shown on the card screen
KM_FORM = "km_form"                # 9.14a: vehicle whose km form is open (only «Км шалгах» rows open it)
KM_PREVIEW = "km_preview"          # 9.14a: the confirm step's preview (vehicle_id + API answer)
SEARCH_PENDING = "search_pending"  # query to search on arrival
RECENT = "recent_vehicles"         # "Сүүлд үзсэн": [{id, identifier, company, status}], this session only
RECENT_MAX = 5
DIAG = "diag"                      # True -> record result shows the photo size (8.4, ?diag=1)
LOGIN_ON = "login_on"              # True -> the API has a password: home shows «Гарах» (8.5r)

# DESIGN v5 (T9, mockup). Type: home title 26/600 · screen title 20/600 · section 13/600 grey
# (or 16/600 dark) · body 15/400 · labels 14/500 · big numbers 34/600 (status) and 26/600 (tiles).
# Max weight 600, line-height 1.4. Spacing: page 12/20/40, element 12, card padding 20, field 16.
CSS = """
<style>
:root {--ink:#111827; --ink2:#374151; --muted:#4B5563; --faint:#6B7280; --line:#EEF0F3; --fill:#F3F4F6;
  --pri:#1F4E9D; --pri-dark:#173B78; --pri-tint:#EAF0FA; --r:18px;
  --shadow:0 1px 2px rgba(16,24,40,.04), 0 4px 16px rgba(16,24,40,.05);}
.stApp, .stApp p, .stApp input, .stApp button, .stApp label {line-height: 1.4;}
/* 5.6: the phone's own system font (iPhone: San Francisco, Android: Roboto). Montserrat 400 has thin
   strokes and read as "light" on iPhone at 13-15 px; a system font also works when web fonts are
   blocked (Lockdown Mode) and needs no download. Material icon spans keep their icon font. */
body, body *:not([data-testid="stIconMaterial"]) {font-family: -apple-system, BlinkMacSystemFont,
  "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif !important;}
.stApp {font-weight: 400;}
.stApp input::placeholder, .stApp textarea::placeholder {color: var(--muted) !important; opacity: 1 !important;}
/* 8.1: iPhone Safari zooms the page in when a field under 16 px gets focus -> every field 16 px
   (bigger rules further down, e.g. liters 18 px, still win). touch-action: manipulation turns off
   double-tap zoom on tap targets only; pinch zoom stays (viewport meta is not touched). */
.stApp input, .stApp textarea, .stApp select, [data-baseweb="select"] > div {font-size: 16px !important;}
.stApp button, .stApp a, .stApp label, .stApp [role="button"], .stApp [role="option"],
  [data-baseweb="select"], [data-baseweb="popover"] li {touch-action: manipulation;}
/* page: no Streamlit top bar; 480 px column, centered */
[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"] {display: none !important;}
.block-container {padding: 12px 20px 40px !important; max-width: 480px;}
/* CSS-only markdown blocks are 0 px tall but still take a gap -> remove them from the layout */
[data-testid="stElementContainer"]:has(style) {display: none;}
[data-testid="stVerticalBlock"] {gap: 12px;}
[class*="st-key-card_"], [class*="st-key-grp_"], [class*="st-key-act_"] {margin-top: 4px;}
b, strong, th {font-weight: 600 !important;}
.stMarkdown p {margin: 0;}
[data-testid="stMarkdownContainer"] {margin-bottom: 0 !important;}  /* Streamlit's -1rem assumes a trailing <p> margin */

/* top row: back chevron + title on one line (inner screens) */
.st-key-topbar {min-height: 48px; gap: 4px !important; margin-bottom: 4px;}
.st-key-back button {min-height: 40px !important; width: 40px; padding: 0 !important; margin-left: -10px; color: var(--ink) !important;}
.st-key-back button p {position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0);}  /* label for screen readers */
.st-key-back button [data-testid="stIconMaterial"] {font-size: 0 !important;}
/* 5.6: chevron drawn as a CSS mask (an image, not a font), so it shows even when icon fonts are blocked */
.st-key-back button::before {content: ""; width: 22px; height: 22px; background: currentColor;
  -webkit-mask: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 -960 960 960'%3E%3Cpath d='M400-80 0-480l400-400 71 71-329 329 329 329-71 71Z'/%3E%3C/svg%3E") center / 18px no-repeat;
  mask: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 -960 960 960'%3E%3Cpath d='M400-80 0-480l400-400 71 71-329 329 329 329-71 71Z'/%3E%3C/svg%3E") center / 18px no-repeat;}
/* 5.6: other icons: if the icon font is blocked, the icon NAME ("keyboard") would show as text ->
   clip each icon to one 1em box (a loaded icon is exactly 1em wide, so nothing changes then) */
[data-testid="stIconMaterial"] {display: inline-block; width: 1em; overflow: hidden; white-space: nowrap; flex: none;}
.stHeading h1, .stHeading h2, .stHeading h3 {margin: 0 !important; padding: 0 !important;}
h1 {font-size: 20px !important; font-weight: 600 !important; letter-spacing: -.01em; line-height: 1.4 !important;}
.st-key-home_title h1 {font-size: 26px !important;}
/* section label: small grey (mockup «Энэ удаа», «Жолооч», «Түүх») */
h2, h3 {font-size: 14px !important; font-weight: 600 !important; color: var(--muted) !important; line-height: 1.4 !important;}
[data-testid="stElementContainer"]:has(> .stHeading h3) {margin: 8px 0 -4px 2px;}
.sec-dark {font-size: 16px; font-weight: 600; color: var(--ink); margin-top: 8px;}
.sec-row {display: flex; justify-content: space-between; align-items: baseline; margin: 8px 0 -4px;}
.sec-row .r {font-size: 13px; color: var(--muted);}
.hint {font-size: 14px; color: var(--muted); margin: -8px 0 0;}

/* widgets: labels 14/500 dark, inputs 52 px grey fill, no border (primary border on focus) */
[data-testid="stWidgetLabel"] {margin-bottom: 8px !important; min-height: 0 !important;}
[data-testid="stWidgetLabel"] p {font-size: 14px !important; font-weight: 500 !important; color: var(--ink2);}
[data-baseweb="input"], [data-baseweb="select"] > div, [data-baseweb="textarea"] {
  border: 1px solid transparent !important; border-radius: 14px !important; background: var(--fill) !important;}
[data-baseweb="input"] {min-height: 52px;}
[data-baseweb="input"] input {font-size: 16px; padding-left: 16px;}  /* 16 px: iOS does not zoom */
[data-baseweb="input"]:focus-within, [data-baseweb="select"] > div:focus-within, [data-baseweb="textarea"]:focus-within {
  border-color: var(--pri) !important;}
[data-testid="stNumberInputContainer"] {border-radius: 14px;}
.st-key-f_odometer_km button, .st-key-f_engine_hours button {display: none;}  /* typed, not stepped (mockup) */
.sub-note {font-size: 13px; color: var(--muted); margin-top: -8px;}
.warn-note {font-size: 13px; font-weight: 500; color: #A05A00;}
.pay-line {font-size: 16px; font-weight: 600; color: var(--ink);}  /* who pays and how much, above «Хадгалах» */
.flt-name {font-size: 15px; font-weight: 600; color: var(--ink); margin-top: 4px;}  /* a chosen filter */
.flt-sum, .flt-split {font-size: 14px; color: var(--ink2);}
[class*="st-key-flt_row_"] {flex-wrap: nowrap !important; gap: 8px !important;}
.price-big {font-size: 28px; font-weight: 700; color: var(--ink);}  /* the typed price, so a missing 000 is seen */

/* buttons: primary 54 px, radius 16, soft blue glow; secondary grey; tertiary = text link */
.stButton button, .stFormSubmitButton button, .stLinkButton a {min-height: 52px; border-radius: 16px; padding: 8px 16px;}
.stButton button p, .stFormSubmitButton button p, .stLinkButton a p {font-size: 16px; font-weight: 600;}
.stButton button[kind="primary"], .stFormSubmitButton button[kind="primaryFormSubmit"] {
  min-height: 54px; border: none; box-shadow: 0 6px 16px rgba(31,78,157,.22);}
.stButton button[kind="secondary"], .stFormSubmitButton button[kind="secondaryFormSubmit"], .stLinkButton a {
  background: #fff; border: none; box-shadow: var(--shadow); color: var(--ink);}
[class*="st-key-card_"] .stButton button[kind="secondary"], [class*="st-key-card_"] .stLinkButton a {
  background: var(--fill); box-shadow: none; min-height: 44px; border-radius: 14px;}
[class*="st-key-card_"] .stButton button[kind="secondary"] p, [class*="st-key-card_"] .stLinkButton a p {font-size: 15px;}
.stButton button[kind="tertiary"] {min-height: 44px; padding: 0 4px; color: var(--pri);}
.stButton button[kind="tertiary"] p {font-size: 15px; font-weight: 600;}
.stButton button[kind="tertiary"]:hover {color: var(--pri-dark);}
/* 8.5r: «Гарах» is a link (the API clears the HttpOnly cookie), styled like a tertiary button */
a.logout {display: inline-flex; align-items: center; min-height: 44px; padding: 0 4px; color: var(--pri);
  font-size: 15px; font-weight: 600; text-decoration: none;}
a.logout:hover {color: var(--pri-dark);}
.st-key-link_center {display: flex; justify-content: center;}

/* cards */
[class*="st-key-card_"] {background: #fff; border-radius: var(--r); padding: 20px; box-shadow: var(--shadow); gap: 16px;}
[class*="st-key-card_"] h3 {color: var(--ink) !important; font-size: 16px !important;}

/* pills (destinations, route): 40 px, round, grey; selected = primary */
[data-testid="stButtonGroup"] [role="radiogroup"], [data-testid="stButtonGroup"] > div {gap: 8px;}
[data-testid="stButtonGroup"] button {min-height: 40px; padding: 6px 18px; border: none; background: var(--fill); border-radius: 999px;}
[data-testid="stButtonGroup"] button p {font-size: 15px; font-weight: 500;}
[data-testid="stButtonGroup"] button[aria-checked="true"] {background: var(--pri) !important; color: #fff !important;}
/* oil grade = segmented control: grey track, selected segment white */
:is(.st-key-f_oil_choice, [class*="st-key-flt_choice_"]), :is(.st-key-f_oil_choice, [class*="st-key-flt_choice_"]) [data-testid="stButtonGroup"], :is(.st-key-f_oil_choice, [class*="st-key-flt_choice_"]) div:has(> button) {width: 100% !important; max-width: none !important;}
:is(.st-key-f_oil_choice, [class*="st-key-flt_choice_"]) div:has(> button) {display: flex; background: var(--fill); border-radius: 14px; padding: 4px; gap: 0 !important;}
:is(.st-key-f_oil_choice, [class*="st-key-flt_choice_"]) button {flex: 1 1 0; min-width: 0; padding: 4px 2px !important; min-height: 44px; border-radius: 11px !important; background: transparent !important; color: var(--ink2) !important;}
:is(.st-key-f_oil_choice, [class*="st-key-flt_choice_"]) button[aria-checked="true"] {background: #fff !important; color: var(--ink) !important; box-shadow: 0 1px 3px rgba(16,24,40,.12);}
:is(.st-key-f_oil_choice, [class*="st-key-flt_choice_"]) button[aria-checked="true"] p {font-weight: 600;}
:is(.st-key-f_oil_choice, [class*="st-key-flt_choice_"]) button p, :is(.st-key-f_oil_choice, [class*="st-key-flt_choice_"]) button div {overflow: visible !important; text-overflow: clip !important; white-space: nowrap;}
[class*="st-key-flt_choice_"] button {flex: 1 1 auto;}  /* Airtable task 5: the long answer gets more room */
[data-testid="stMultiSelect"] input:focus-visible {outline: none !important;}  /* the whole field shows the focus */
/* liters: label left, stepper right */
.st-key-liters_row {align-items: center !important;}
.st-key-f_liters [data-testid="stNumberInputContainer"] {background: var(--fill); padding: 4px; height: 56px;}
.st-key-f_liters [data-testid="stNumberInputContainer"] > div:last-child {display: contents;}
.st-key-f_liters [data-testid="stNumberInputStepDown"] {order: -1;}
.st-key-f_liters [data-testid="stNumberInputStepDown"], .st-key-f_liters [data-testid="stNumberInputStepUp"] {
  width: 48px; height: 48px; border-radius: 11px; background: #fff; box-shadow: 0 1px 2px rgba(16,24,40,.08);}
.st-key-f_liters [data-baseweb="input"] {min-height: 48px; background: transparent !important;}
.st-key-f_liters input {text-align: center; font-size: 18px !important; font-weight: 600; padding: 0 !important;}
.st-key-liters_row .k {font-size: 15px; font-weight: 500;} .st-key-liters_row .s {font-size: 13px; color: var(--muted);}

[data-testid="stExpander"] details {border: none; background: transparent;}
[data-testid="stExpander"] summary {padding: 0; min-height: 32px;}
[data-testid="stExpander"] summary p {font-size: 15px; font-weight: 600; color: var(--pri);}
[data-testid="stExpander"] summary svg, [data-testid="stExpander"] summary [data-testid="stIconMaterial"] {display: none;}
[data-testid="stExpanderDetails"] {padding: 12px 0 0 !important;}
[data-testid="stFileUploaderDropzone"] {border: none; background: var(--fill); border-radius: 14px;}
[data-testid="stCameraInputButton"] {border: none !important; background: var(--fill);}

/* home: brand row, stats, action rows */
.brand {display: flex; align-items: center; gap: 12px; min-height: 44px; margin-bottom: 12px;}
.logo {width: 32px; height: 32px; border-radius: 10px; background: var(--pri); color: #fff; font-size: 13px; font-weight: 600;
  display: flex; align-items: center; justify-content: center; flex: none;}
.bname {font-size: 15px; font-weight: 500; color: var(--ink2);}
.bdate {margin-left: auto; font-size: 13px; color: var(--muted); text-align: right;}
.greet {font-size: 15px; color: var(--muted); margin-top: -6px;}
.stats {display: grid; grid-template-columns: repeat(3, 1fr); background: #fff; border-radius: var(--r); box-shadow: var(--shadow);
  padding: 16px 0; margin-top: 8px;}
.stats > div {padding: 0 16px;} .stats > div + div {border-left: 1px solid var(--line);}
.stats .k {font-size: 13px; color: var(--muted);} .stats .v {font-size: 26px; font-weight: 600; margin-top: 4px; line-height: 1.2;}
/* tappable rows: HTML row + the real button/link stretched over it (one tap target, keeps its label) */
[class*="st-key-act_"] {position: relative; background: #fff; border-radius: var(--r); padding: 16px 20px;
  box-shadow: var(--shadow); gap: 0 !important;}
.st-key-act_record {background: var(--pri); box-shadow: 0 8px 20px rgba(31,78,157,.25); padding: 20px;}
[class*="st-key-act_"] [data-testid="stElementContainer"]:has(.stButton, .stPageLink) {
  position: absolute; inset: 0; margin: 0; z-index: 2; height: 100%;}
[class*="st-key-act_"] .stButton, [class*="st-key-act_"] .stPageLink {height: 100%;}
[class*="st-key-act_"] .stButton button, [class*="st-key-act_"] .stPageLink a {width: 100%; height: 100%; min-height: 0;
  background: transparent !important; border: none !important; box-shadow: none !important; border-radius: inherit;}
[class*="st-key-act_"] .stButton button *, [class*="st-key-act_"] .stPageLink a * {opacity: 0;}
[class*="st-key-grp_"] {background: #fff; border-radius: var(--r); box-shadow: var(--shadow); gap: 0 !important; overflow: hidden;}
[class*="st-key-grp_"] [class*="st-key-act_"] {background: transparent; box-shadow: none; border-radius: 0; margin: 0;}
[class*="st-key-grp_"] [data-testid="stLayoutWrapper"] + [data-testid="stLayoutWrapper"] [class*="st-key-act_"]::before {
  content: ""; position: absolute; top: 0; left: 20px; right: 20px; border-top: 1px solid var(--line);}
.st-key-grp_nav [data-testid="stLayoutWrapper"] + [data-testid="stLayoutWrapper"] [class*="st-key-act_"]::before {left: 84px; right: 0;}
.act {display: flex; align-items: center; gap: 16px; min-height: 48px;}
.act-ic {width: 48px; height: 48px; border-radius: 14px; display: flex; align-items: center; justify-content: center;
  background: var(--pri-tint); color: var(--pri); flex: none;}
.act-ic.amber {background: #FFF4E0; color: #A05A00;} .act-ic.green {background: #E8F5EE; color: #1E7A4C;}
.act-ic svg {width: 24px; height: 24px; fill: currentColor;}
.act-t {font-size: 17px; font-weight: 600; color: var(--ink);}
.act-s {font-size: 14px; color: var(--muted); margin-top: 2px;}
.act-go {margin-left: auto; color: var(--faint); display: flex;} .act-go svg {width: 22px; height: 22px; fill: currentColor;}
.badge {margin-left: auto; min-width: 26px; height: 26px; padding: 0 8px; border-radius: 13px; background: #B42318; color: #fff;
  font-size: 13px; font-weight: 600; display: flex; align-items: center; justify-content: center;}
.st-key-act_record .act-ic {background: rgba(255,255,255,.16); color: #fff;}
.st-key-act_record .act-t {color: #fff; font-size: 18px;} .st-key-act_record .act-s {color: #DCE5F5;}
.st-key-act_record .act-go {color: #fff;}
.vrow {display: flex; align-items: center; gap: 12px; min-height: 36px;}
.vrow .co {flex: 1; min-width: 0; font-size: 14px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;}
.st {display: inline-flex; align-items: center; gap: 6px; font-size: 14px; font-weight: 500; white-space: nowrap;}

/* plate + chips */
.plate {display: inline-block; font-size: 15px; font-weight: 600; letter-spacing: .02em; font-variant-numeric: tabular-nums;
  background: var(--fill); border-radius: 10px; padding: 6px 12px; white-space: nowrap; color: var(--ink);}
.plate.lg {font-size: 24px; background: #fff; border: 1px solid #E5E7EB; border-radius: 14px; padding: 6px 16px;}
.plate-row {display: flex; flex-wrap: wrap; align-items: center; gap: 10px;}
.chip {display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; border-radius: 999px; font-size: 13px; font-weight: 500;
  background: var(--fill); color: var(--ink2);}
.chip.known {background: #E8F5EE; color: #1E7A4C;} .chip.new {background: var(--pri-tint); color: var(--pri);}
.dot {display: inline-block; width: 8px; height: 8px; border-radius: 50%; flex: none;}
.seg-ic {flex: none; font-size: .9em; line-height: 1;}  /* 9.12-3: ⭐ «Байнгын» in place of a dot */
.muted {color: var(--muted); font-size: 14px;}
.line {color: var(--muted); font-size: 15px; margin-top: -4px;}
.pill-st {display: inline-flex; align-items: center; padding: 4px 12px; border-radius: 999px; font-size: 13px; font-weight: 500; white-space: nowrap;}

/* vehicle header in the forms */
.vh {display: flex; align-items: center; gap: 14px;}
.vh-tile {width: 52px; height: 52px; border-radius: 14px; background: linear-gradient(160deg, #3A4152, #1F2430); flex: none;
  display: flex; align-items: center; justify-content: center;}
.vh-tile i {width: 26px; height: 11px; border-radius: 3px; background: #fff;}
.vh-id {font-size: 19px; font-weight: 600; letter-spacing: .01em;}
.vh-sub span {display: inline-flex; align-items: center; gap: 6px; white-space: nowrap;}
.vh-sub {display: flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 500; margin-top: 2px;}
.vh-big {font-size: 22px; font-weight: 600; letter-spacing: .01em;}
.st-key-vh_row {align-items: center !important; flex-wrap: nowrap !important;}
.st-key-vh_row > [data-testid="stElementContainer"]:first-child {flex: 1 1 auto; min-width: 0; width: auto !important;}
.st-key-vh_row > [data-testid="stElementContainer"]:last-child {flex: none; width: auto !important;}
.strip {position: relative; height: 84px; border-radius: var(--r); overflow: hidden; background: linear-gradient(160deg, #4A5160, #1F2430);}
.strip img {width: 100%; height: 100%; object-fit: cover; display: block;}
.strip .ok {position: absolute; top: 10px; left: 12px; display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px;
  border-radius: 10px; background: rgba(17,24,39,.6); color: #fff; font-size: 13px; font-weight: 500;}
.strip .ok svg {width: 16px; height: 16px; fill: currentColor;}

/* 8.4 record start + result (Ari's mockup) */
.st-key-rec_alt {flex-wrap: nowrap !important; gap: 12px !important; align-items: stretch;}
.st-key-rec_alt > [data-testid="stElementContainer"] {flex: 1 1 0 !important; min-width: 0; width: auto !important;}
.st-key-btn_manual button {min-height: 56px; height: 56px; border: 1px solid #D5D9E0 !important; border-radius: 14px;
  background: #fff; box-shadow: none !important;}
.st-key-btn_manual button p {font-weight: 500;}
.st-key-link_fleet_capture button {padding: 0 4px;}
.rec-photo {height: 200px; border-radius: var(--r); overflow: hidden; background: #2B2F36;}
.rec-photo img {width: 100%; height: 100%; object-fit: contain; display: block;}
.rec-banner {display: flex; align-items: center; gap: 8px; border-radius: 12px; padding: 12px 14px; font-size: 15px; font-weight: 500;}
.rec-banner.ok, .rec-banner.known {background: #E7F5EC; color: #14532D;}
.rec-banner.warn {background: #FFF4E5; color: #7A3E00;}
.rec-banner.new {background: #EAF0FA; color: #1F4E9D;}
.rec-banner.phone, .rec-banner.error {background: #F3F4F6; color: #4B5563;}
/* 9.16b: plate screen unpaid notice (drawn only when the truck has an «Авлага» service) */
.unpaid-box {background: #FFF4E5; color: #7A3E00; border-radius: 12px; padding: 12px 14px;}
.unpaid-box .t {font-size: 15px; font-weight: 600;} .unpaid-box .a {font-size: 14px; margin-top: 2px;}
.st-key-rec_unpaid_btns {flex-wrap: nowrap !important; gap: 8px !important;}
.rec-banner svg {width: 20px; height: 20px; fill: currentColor; flex: none;}
/* Streamlit 1.64 text input = react-aria: the visible box is stTextInputRootElement */
[class*="st-key-plate_field"] [data-testid="stTextInputRootElement"] {height: 64px; background: #fff !important;
  border: 2px solid #D5D9E0 !important; border-radius: 14px !important;}
.st-key-plate_field_read [data-testid="stTextInputRootElement"] {border-color: var(--pri) !important;}
[class*="st-key-plate_field"] [data-testid="stTextInputRootElement"]:focus-within {border-color: var(--pri) !important;}
.stApp [class*="st-key-plate_field"] input {height: 100%; font-size: 28px !important; font-weight: 600; letter-spacing: 2px;
  text-align: center; padding: 0 8px;}
.stApp [class*="st-key-plate_field"] input::placeholder {font-weight: 400; letter-spacing: 0;}

/* status block (card) + arrival block (recognized truck) */
.pc {border-radius: 16px; padding: 18px 20px;}
.pc-top {display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 600;}
.pc-big {font-size: 34px; font-weight: 600; line-height: 1.2; margin: 8px 0 4px;}
.pc-big span {font-size: 16px; font-weight: 500;}
.pc-date {font-size: 15px; font-weight: 500;}
.pc-range {font-size: 13px;}
.pc-note {font-size: 13px; margin-top: 10px;}
.pc-pending {font-size: 15px; font-weight: 500; color: var(--ink2);}
.pc.sm .pc-big {font-size: 28px; margin: 6px 0 2px;} .pc.sm .pc-date {font-size: 13px;}

/* label · value rows (card facts, «Өмнөх удаа», oil/driver) */
.kv > div {display: flex; justify-content: space-between; align-items: baseline; gap: 16px; padding: 14px 0;}
.kv > div + div {border-top: 1px solid var(--line);}
.kv > div:first-child {padding-top: 0;} .kv > div:last-child {padding-bottom: 0;}
.kv .k {font-size: 15px; color: var(--muted); white-space: nowrap;}
.kv .v {font-size: 15px; font-weight: 600; text-align: right; overflow-wrap: anywhere;}
.kv.sm .v {font-weight: 500; font-size: 14px;} .kv.sm .k {font-size: 14px;} .kv.top {border-top: 1px solid var(--line); padding-top: 14px;}

/* history timeline */
.tl > div {position: relative; padding: 0 0 18px 28px;}
.tl > div:last-child {padding-bottom: 0;}
.tl > div::before {content: ""; position: absolute; left: 3px; top: 7px; width: 9px; height: 9px; border-radius: 50%; background: #D1D5DB;}
.tl > div:first-child::before {background: var(--pri);}
.tl > div:not(:last-child)::after {content: ""; position: absolute; left: 7px; top: 22px; bottom: 4px; width: 1px; background: #E5E7EB;}
.tl .h {display: flex; justify-content: space-between; gap: 12px;}
.tl .d {font-size: 16px; font-weight: 500;} .tl .km {font-size: 14px; color: var(--muted); white-space: nowrap;}
.tl .s {font-size: 14px; color: var(--muted); margin-top: 2px;}
/* 9.6b-5: payment pill under a service (card timeline, dashboard history) */
.pill-st.pay {padding: 2px 10px; font-size: 12px; margin-top: 6px;}
/* 9.16b: payment block of the latest service (truck card, dashboard panel) */
.payb .top {display: flex; align-items: center; justify-content: space-between; gap: 12px;}
.payb .pill-st {margin: 0;} .payb .amt {font-size: 18px; font-weight: 600; white-space: nowrap;
  font-variant-numeric: tabular-nums;}
.payb .note {font-size: 13px; color: var(--muted); margin-top: 6px;}
[class*="st-key-pay_btns_"] {flex-wrap: nowrap !important; gap: 8px !important;}

/* reminders / dashboard tiles */
.tiles {display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-top: 4px;}
.tiles.two {grid-template-columns: repeat(2, 1fr);}
.tiles > div {background: #fff; border-radius: var(--r); box-shadow: var(--shadow); padding: 16px 18px;}
.tiles .v {font-size: 26px; font-weight: 600; line-height: 1.2;} .tiles .k {font-size: 14px; color: var(--muted); margin-top: 4px;}
.tiles .k .dot {margin-right: 6px;}
.rem {display: flex; align-items: center; gap: 12px;}
.rem.sep {border-top: 1px solid var(--line); padding-top: 16px; margin-top: 4px;}
.rem .who {flex: 1; min-width: 96px;} .rem .n {font-size: 15px; font-weight: 500;}
.rem .m {font-size: 13px; color: var(--muted);}
/* 9.14a: «Км бүртгэл» rows — text takes the row, «Буцаах» stays at the right; a flagged reason in red */
[class*="st-key-km_row_"] {flex-wrap: nowrap !important;}
[class*="st-key-km_row_"] > [data-testid="stElementContainer"]:first-child {flex: 1 1 auto; min-width: 0; width: auto !important;}
.km-r .t {font-size: 14px; font-variant-numeric: tabular-nums;} .km-r .why {font-size: 13px; color: #B42318; margin-top: 2px;}
[data-testid="stCode"] pre {background: #F6F7F9; border: none; border-radius: 12px; font-size: 14px;}
[data-testid="stCode"] pre, [data-testid="stCode"] code {font-family: -apple-system, BlinkMacSystemFont,
  "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif !important;}
.note-line {display: flex; align-items: center; gap: 6px; font-size: 13px; color: var(--muted);}

/* success */
.done {width: 64px; height: 64px; margin: 8px auto; border-radius: 50%; background: #E8F5EE; color: #1E7A4C;
  display: flex; align-items: center; justify-content: center; font-size: 32px; font-weight: 600;}
.done-title {text-align: center; font-size: 22px; font-weight: 600; margin: 0 0 16px;}
.center {display: flex; justify-content: center;}
[class*="st-key-photo_preview"] img {border-radius: 12px; object-fit: cover;}
/* visible focus ring (keyboard / switch users), reduced motion */
button:focus-visible, input:focus-visible, a:focus-visible, [role="radio"]:focus-visible {outline: 3px solid var(--pri) !important; outline-offset: 2px;}
@media (prefers-reduced-motion: reduce) {* {transition: none !important; animation: none !important;}}
</style>
"""

# Material Symbols paths (Apache 2.0), inline so no icon font/class is needed in HTML blocks.
ICONS = {
    "camera": "M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4zM9 2 7.17 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 "
              "2-.9 2-2V6c0-1.1-.9-2-2-2h-3.17L15 2H9zm3 15c-2.76 0-5-2.24-5-5s2.24-5 5-5 5 2.24 5 5-2.24 5-5 5z",
    "search": "M15.5 14h-.79l-.28-.27A6.47 6.47 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 "
              "4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z",
    "bell": "M12 22c1.1 0 2-.9 2-2h-4c0 1.1.89 2 2 2zm6-6v-5c0-3.07-1.64-5.64-4.5-6.32V4c0-.83-.67-1.5-1.5-1.5s-1.5.67-1.5 "
            "1.5v.68C7.63 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2z",
    "chevron": "M10 6 8.59 7.41 13.17 12l-4.58 4.59L10 18l6-6z",
    "check": "M9 16.17 4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z",
    "send": "M2.01 21 23 12 2.01 3 2 10l15 2-15 2z",
    "chart": "M5 9.2h3V19H5zM10.6 5h2.8v14h-2.8zm5.6 8H19v6h-2.8z",
}


def icon(name: str) -> str:
    return f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="{ICONS[name]}"/></svg>'


def inject_css() -> None:
    """DESIGN v5 tweaks on top of the theme (.streamlit/config.toml)."""
    st.markdown(CSS, unsafe_allow_html=True)


def html_block(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


# --- layout ------------------------------------------------------------------------

def header(title: str, back: str | None = None) -> None:
    """Screen header: back chevron (inner screens) + title 20/600 on one row (mockup)."""
    with st.container(key="topbar", horizontal=True, vertical_alignment="center"):
        if back:
            if st.button("Буцах", key="back", type="tertiary", icon=":material/arrow_back_ios_new:"):
                st.switch_page(back)
        st.title(title, anchor=False)


def home_header(today: date) -> None:
    """Home: «ГЭ» mark + «Гео-Эксперт» + today's date, then the big greeting."""
    html_block(f'<div class="brand"><span class="logo">ГЭ</span><span class="bname">Гео-Эксперт</span>'
               f'<span class="bdate">{html.escape(logic.today_text(today))}</span></div>')
    with st.container(key="home_title"):
        st.title("Сайн байна уу", anchor=False)


def section(title: str, right: str = "", hint: str = "") -> None:
    """Dark 16/600 section title (+ optional grey text on the right, grey hint below)."""
    right_html = f'<span class="r">{html.escape(right)}</span>' if right else ""
    hint_html = f'<div class="hint" style="margin-top:4px">{html.escape(hint)}</div>' if hint else ""
    html_block(f'<div class="sec-row"><div><div class="sec-dark" style="margin:0">{html.escape(title)}</div>'
               f'{hint_html}</div>{right_html}</div>')


def kv_rows(pairs: list[tuple[str, str]], extra_class: str = "") -> str:
    """Label left (grey) · value right (600), thin lines between (card facts, oil/driver)."""
    rows = "".join(f'<div><span class="k">{html.escape(k)}</span><span class="v">{html.escape(v)}</span></div>'
                   for k, v in pairs)
    return f'<div class="kv {extra_class}">{rows}</div>'


def known_chip_html(card: dict | None) -> str:
    """«Бүртгэлтэй · N удаа ирсэн» or «Шинэ машин» (small tinted chip)."""
    if card:
        text, cls = f"Бүртгэлтэй · {card.get('service_count', 0)} удаа ирсэн", "known"
    else:
        text, cls = "Шинэ машин", "new"
    return f'<span class="chip {cls}">{html.escape(text)}</span>'


def segment_chip_html(segment: str | None, service_count: int | None = None) -> str:
    """Small grey chip next to the plate: segment mark + «Байнгын · 3 удаа» (word, never color alone)."""
    parts = [logic.segment_label(segment)] if segment else []
    if service_count:
        parts.append(f"{service_count} удаа")
    if not parts:
        return ""
    return f'<span class="chip">{segment_mark_html(segment)}{html.escape(" · ".join(parts))}</span>'


def segment_mark_html(segment: str | None) -> str:
    """The mark before a segment word, the same on every screen: ⭐ for «Байнгын» (9.12-3),
    a colored dot for the others, nothing for «Бүгд» / no segment."""
    icon = logic.SEGMENT_ICONS.get(segment or "")
    return f'<span class="seg-ic" aria-hidden="true">{icon}</span>' if icon else _dot(logic.SEGMENT_DOTS.get(segment or ""))


def _dot(color: str | None) -> str:
    return f'<i class="dot" style="background:{color}"></i>' if color else ""


def plate_box(identifier: str, *chips: str, large: bool = False) -> None:
    """Plate chip (grey fill, 600, spaced letters; large = white with a thin line) + small chips beside it."""
    cls = "plate lg" if large else "plate"
    html_block(f'<div class="plate-row"><span class="{cls}">{html.escape(identifier or "")}</span>{"".join(chips)}</div>')


def status_html(status: str | None) -> str:
    """«● Хэтэрсэн» in the status color ('' when there is no prediction)."""
    if status not in logic.STATUS_COLORS:
        return ""
    fg = logic.STATUS_COLORS[status][0]
    return f'<span class="st" style="color:{fg}">{_dot(fg)}{html.escape(logic.PREDICTION_STATUS_LABELS[status])}</span>'


@contextmanager
def action_card(key: str, icon_name: str, title: str, subtitle: str, tone: str = "", badge: int | None = None):
    """Row card: icon + title + 1-line subtitle + chevron (or a red count badge). The caller puts
    the real st.button / st.page_link inside; CSS stretches it over the whole row (one tap target,
    keeps its accessible label)."""
    end = f'<span class="badge">{badge}</span>' if badge else f'<span class="act-go">{icon("chevron")}</span>'
    with st.container(key=key):
        html_block(
            f'<div class="act"><span class="act-ic {tone}">{icon(icon_name)}</span>'
            f'<div><div class="act-t">{html.escape(title)}</div><div class="act-s">{html.escape(subtitle)}</div></div>'
            f'{end}</div>'
        )
        yield


def recent_rows(key_prefix: str) -> bool:
    """«Сүүлд үзсэн» rows in one white card: plate · company · status; tap -> card. False if empty."""
    recent = st.session_state.get(RECENT, [])
    if not recent:
        return False
    with st.container(key=f"grp_{key_prefix}"):
        for item in recent:
            with st.container(key=f"act_{key_prefix}_{item['id']}"):
                html_block(f'<div class="vrow"><span class="plate">{html.escape(item["identifier"])}</span>'
                           f'<span class="co">{html.escape(item["company"])}</span>{status_html(item.get("status"))}</div>')
                # width="stretch": a content-width button left the right end of the row untappable (5.9b)
                if st.button(f"{item['identifier']} · {item['company']}", key=f"{key_prefix}_{item['id']}",
                             width="stretch"):
                    go_card(item["id"])
    return True


def session_cookie() -> str | None:
    """The browser's login cookie. Streamlit reads it from the page request / websocket
    handshake (HttpOnly is fine: the server reads it, JavaScript never does). Tests replace this."""
    return st.context.cookies.get(auth.COOKIE_NAME)


@st.cache_data(ttl=60, show_spinner=False)
def auth_status(token: str | None) -> dict | None:
    """auth.status, cached 60 s per token: every rerun checks, without one API call per click.
    An ApiError is not cached (Streamlit never caches an exception)."""
    return auth.status(token)


def logout_button() -> None:
    """«Гарах» at the bottom of home (only when login is on). A plain link in the SAME tab:
    GET /auth/logout deletes the cookie and shows the login page."""
    if st.session_state.get(LOGIN_ON):
        html_block(f'<a class="logout" href="{auth.LOGOUT_URL}" target="_self">Гарах</a>')


# --- navigation ----------------------------------------------------------------------

def go_record(identifier_type: str, identifier: str, card: dict | None) -> None:
    """Open the service form for this vehicle (card=None -> new vehicle)."""
    st.session_state[REC_PENDING] = {"identifier_type": identifier_type, "identifier": identifier, "card": card}
    st.switch_page(RECORD_PAGE)


def go_record_start() -> None:
    """Open the record screen at the camera step (a new truck)."""
    st.session_state[REC_RESET] = True
    st.switch_page(RECORD_PAGE)


def go_card(vehicle_id: int) -> None:
    st.session_state[CARD_ID] = vehicle_id
    st.switch_page(CARD_PAGE)


def remember_viewed(card: dict) -> None:
    """Put this vehicle first in «Сүүлд үзсэн» (session only, max RECENT_MAX)."""
    item = {"id": card["id"], "identifier": card["identifier"],
            "company": (card.get("company") or {}).get("name", ""),
            "status": (card.get("prediction") or {}).get("status")}
    recent = [r for r in st.session_state.get(RECENT, []) if r["id"] != item["id"]]
    st.session_state[RECENT] = [item, *recent][:RECENT_MAX]


# --- API helpers ---------------------------------------------------------------------

def show_api_error(exc: api_client.ApiError) -> None:
    for message in logic.error_messages(exc.status, exc.detail):
        st.error(message)


def recognize_photo_box(photo) -> tuple[str, bool, str, list[float] | None]:
    """Send an uploaded/camera photo to POST /plates/recognize.

    Returns (plate, needs_manual, message, plate box or None). Any API failure ->
    ("", True, message, None): the oil changer types the plate, so recognition can never block the flow.
    """
    try:
        result = api_client.recognize_plate(photo.getvalue(), photo.name or "photo.jpg",
                                            logic.photo_content_type(photo.name, photo.type))
    except api_client.ApiError as exc:
        return "", True, logic.recognize_error_message(exc.status), None
    box = (result.get("detection") or {}).get("box")
    return (*logic.recognize_outcome(result), box)


def recognize_photo(photo) -> tuple[str, bool, str]:
    """(plate, needs_manual, message) — recognize_photo_box without the box."""
    return recognize_photo_box(photo)[:3]


def _decodable(data: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
    except (UnidentifiedImageError, OSError, ValueError):
        return False
    return True


def photo_preview(data: bytes | None, name: str | None = None) -> None:
    """Small preview of the photo just taken/uploaded. Never crashes the flow: a photo the
    browser-side decoder cannot read (e.g. iPhone HEIC — the API converts it, the UI has no
    HEIC decoder) shows a text line instead."""
    if not data:
        return
    if not _decodable(data):
        html_block(f'<span class="muted">Зураг: {html.escape(name or "")} (урьдчилж харах боломжгүй)</span>')
        return
    with st.container(key="photo_preview"):
        st.image(data, width=120)  # thumbnail


def plate_strip(data: bytes | None, box: list[float] | None) -> None:
    """Recognized truck: dark strip with the plate area of the photo + «✓ Автоматаар уншсан».

    The crop is made here, in memory, and sent only to this browser (D-070). No photo or an
    undecodable one (HEIC) -> the strip without an image.
    """
    jpeg = _plate_crop(data, box, zoom=2.6, aspect=4.2, size=(900, 300))
    img_html = f'<img alt="" src="data:image/jpeg;base64,{base64.b64encode(jpeg).decode()}">' if jpeg else ""
    html_block(f'<div class="strip">{img_html}<span class="ok">{icon("check")}Автоматаар уншсан</span></div>')


def _plate_crop(data: bytes | None, box: list[float] | None, zoom: float, aspect: float,
                size: tuple[int, int]) -> bytes | None:
    """JPEG of the area around the plate box (zoom x box width, width/height = aspect), or the
    whole photo when there is no box; shrunk to fit `size`. In memory only (D-070).
    None when there is no photo or it cannot be decoded (HEIC)."""
    if not data or not _decodable(data):
        return None
    with Image.open(io.BytesIO(data)) as img:
        img = img.convert("RGB")
        if box and len(box) == 4:
            x1, y1, x2, y2 = box
            cx, cy, w = (x1 + x2) / 2, (y1 + y2) / 2, max(x2 - x1, 1) * zoom
            h = w / aspect
            img = img.crop((max(cx - w / 2, 0), max(cy - h / 2, 0),
                            min(cx + w / 2, img.width), min(cy + h / 2, img.height)))
        img.thumbnail(size)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def photo_view(data: bytes | None, box: list[float] | None, name: str | None = None) -> None:
    """Result screen (8.4): the photo in a dark 200 px box — zoomed to the plate when the
    detector found one, else the whole photo. Undecodable (HEIC) -> one text line."""
    if not data:
        return
    jpeg = _plate_crop(data, box, zoom=3.0, aspect=2.2, size=(900, 420))
    if jpeg is None:
        html_block(f'<span class="muted">Зураг: {html.escape(name or "")} (урьдчилж харах боломжгүй)</span>')
        return
    html_block(f'<div class="rec-photo"><img alt="Машины зураг" '
               f'src="data:image/jpeg;base64,{base64.b64encode(jpeg).decode()}"></div>')


# --- vehicle card parts ------------------------------------------------------------------

def render_prediction(prediction: dict | None) -> None:
    """Not shown since 9.5a (card shows render_target); kept for the reminders work. Status block on a soft tint: dot + status word (never color alone), «5 хоног хоцорсон»
    34/600, «Солих ёстой байсан: 10-р сарын 7», method note; grey line when null."""
    v = logic.prediction_view(prediction)
    if v["pending"]:
        body = f'<div class="pc-pending">{html.escape(v["big"])}</div>'
    else:
        body = (
            f'<div class="pc-top">{_dot(v["fg"])}{html.escape(v["status_label"])}</div>'
            f'<div class="pc-big">{html.escape(v["big"])} <span>{html.escape(v["sub"])}</span></div>'
            f'<div class="pc-date">{html.escape(v["date_line"])}</div>'
            + (f'<div class="pc-range">{html.escape(v["range_line"])}</div>' if v["range_line"] else "")
            + f'<div class="pc-note">{html.escape(v["note"])}</div>'
        )
    html_block(f'<div class="pc" style="background:{v["bg"]};color:{v["fg"]}">{body}</div>')


TARGET_COLORS = ("#1F4E9D", "#EAF0FA")  # brand blue on its tint (same pair as «Эрт ирсэн»)


def render_target(card: dict) -> None:
    """Task 9.5a, card: «Дараагийн тос солилт» · «165 000 км» · «Сүүлд: 150 000 км · 2026-10-01 · +15 000 км».
    Shown instead of the predicted date. Nothing for mine trucks (engine hours only, no target_km).
    9.14a-3b (Ari): the target km is the big number, the due day small next to it:
    «574 255 км  ~2026-11-17» (the API's next_due_date; no date without a km/day)."""
    last = card.get("last_service") or {}
    if last.get("target_km") is None:
        return
    fg, bg = TARGET_COLORS
    step = logic.format_number(last["target_km"] - last["odometer_km"], "км")
    # no-break spaces: «574 255 км» never splits; «.pc-big span» is the small sub-text style
    big = html.escape(logic.target_text(last)).replace(" ", "\u00a0")
    due = logic.next_due_text(card)
    if due:
        big += f" <span>{html.escape(due)}</span>"
    since = " · ".join([logic.format_number(last["odometer_km"], "км"), last.get("service_date") or logic.NOT_GIVEN])
    html_block(
        f'<div class="pc" style="background:{bg};color:{fg}">'
        f'<div class="pc-top">{_dot(fg)}Дараагийн тос солилт</div>'
        f'<div class="pc-big">{big}</div>'
        f'<div class="pc-date">Сүүлд: {html.escape(since)} · +{html.escape(step)}</div></div>'
    )


def render_arrival(prediction: dict | None) -> None:
    """Not shown since 9.5a (form shows the target km). Recognized truck: «Цагтаа ирсэн · 2 хоног эрт ирсэн · Таамаглаж байсан огноо: …» (nothing when null)."""
    a = logic.arrival_view(prediction)
    if not a:
        return
    html_block(
        f'<div class="pc sm" style="background:{a["bg"]};color:{a["fg"]}">'
        f'<div class="pc-top">{_dot(a["fg"])}{html.escape(a["label"])}</div>'
        f'<div class="pc-big">{html.escape(a["big"])} <span>{html.escape(a["sub"])}</span></div>'
        f'<div class="pc-date">Таамаглаж байсан огноо: {html.escape(a["date"])}</div></div>'
    )


def render_tiles(card: dict) -> None:
    """Fact rows (label left, value right): last change, «15W-40 · ердийн 32 л», driver.
    9.14a-3b: no «Чиглэл» (D-111, old values stay in the DB) and no km/day row (it is in the
    «Км бүртгэл» title)."""
    last = card.get("last_service") or {}
    pairs = [
        ("Сүүлд солисон", last.get("service_date") or logic.NOT_GIVEN),
        ("Тос", logic.oil_pair_text(last, card.get("usual_liters"))),
        ("Жолооч", logic.driver_text(last.get("driver_name"), last.get("driver_phone"))),
    ]
    with st.container(key="card_facts"):
        html_block(kv_rows(pairs))


def _history_sub(service: dict) -> str:
    """Timeline second line: oil · liters (9.14a-3b: no destination, D-111)."""
    return f'{service.get("oil_grade") or logic.NOT_GIVEN} · {logic.format_number(service.get("liters"), "л")}'


def payment_pill_html(service: dict) -> str:
    """Payment pill of one history row: «Төлсөн» / «Авлага» / «Хүлээгдэж байна» (9.16b), with the price
    when there is one («Авлага · 60 000₮»); '' for a service saved before 9.16b (the API sends null)."""
    badge = logic.payment_badge(service)
    if badge is None:
        return ""
    label, fg, bg = badge
    amount = logic.badge_amount(service)
    if not amount and service.get("amount_due") is not None:
        amount = logic.money_text(service["amount_due"])  # Artlab-era answers (9.6b-5) had only amount_due
    text = html.escape(label)
    if amount:  # the amount never splits across lines («85 000₮» with a no-break space)
        text += " · " + html.escape(amount).replace(" ", "\u00a0")
    return f'<span class="pill-st pay" style="color:{fg};background:{bg}">{text}</span>'


def company_payer_html(service: dict) -> str:
    """Airtable task 3: who owes it, only when that is a company (the driver is the usual case)."""
    if service.get("payer") != "company":
        return ""
    return f'<div class="s">{html.escape(logic.payer_text(service))}</div>'


def filters_html(service: dict) -> str:
    """Airtable task 5: the filters from us, one small line; '' when there are none."""
    text = logic.supplied_text(service)
    return f'<div class="s">Фильтр: {html.escape(text)}</div>' if text else ""


def render_history(history: list[dict]) -> None:
    """«Түүх»: timeline, newest first (blue dot), date + km, then oil · liters,
    then the payment pill (9.6b-5, only when payments are connected)."""
    st.subheader("Түүх")
    with st.container(key="card_history"):
        if not history:
            html_block('<span class="muted">Түүх алга.</span>')
            return
        rows = "".join(
            f'<div><div class="h"><span class="d">{html.escape(s.get("service_date", ""))}</span>'
            f'<span class="km">{html.escape(logic.service_meter_text(s))}</span></div>'
            f'<div class="s">{html.escape(_history_sub(s))}</div>{filters_html(s)}{payment_pill_html(s)}{company_payer_html(s)}</div>'
            for s in history
        )
        html_block(f'<div class="tl">{rows}</div>')


# --- 9.16b: manual payment of the latest service (truck card + dashboard panel) --------------

PAY_MSG = "pay_msg"      # (where, level, text): shown once in that block
PAY_UNDO = "pay_undo"    # service id whose «Буцаах» waits for «Тийм»
PAY_EDIT = "pay_edit"    # service id whose price field is open
PAY_FIRST = "pay_first"  # service id whose «Төлсөн» waits for that price
PAY_TYPED = "pay_typed"  # True = that field was edited since it was opened
PAY_PHONE = "pay_phone"  # Airtable task 3: {id, where, action, price or items}: waits for the driver's phone
PAY_FILTERS = "pay_filters"          # Airtable task 5: service id whose filters are being corrected
PAY_FILTERS_ASK = "pay_filters_ask"  # its open «Нэг ширхэг нь … зөв үү?»
PAY_ASK = "pay_ask"      # the open «Үнэ … зөв үү?» of that field (logic.price_question + where)


def _pay_say(where: str, level: str, text: str) -> None:
    st.session_state[PAY_MSG] = (where, level, text)


def on_payment(service_id: int, action: str, where: str, phone: str | None = None) -> None:
    """«Төлсөн» / «Авлага» / «Буцаах» (after «Тийм»). The screen reloads the card on the next draw.
    A debt needs a phone and «Төлсөн» needs a price (Airtable task 3): the API says so, the panel asks for it."""
    for key in (PAY_UNDO, PAY_PHONE):
        st.session_state.pop(key, None)
    try:
        api_client.set_payment(service_id, action, phone)
    except api_client.ApiError as exc:
        if logic.phone_is_needed(exc.status, exc.detail):
            st.session_state[PAY_PHONE] = {"id": service_id, "where": where, "action": action}
        elif logic.price_is_needed(exc.status, exc.detail):
            on_price_first(service_id, where)
        _pay_say(where, "error", logic.payment_error_text(exc.status, exc.detail))
    else:
        _pay_say(where, "success", logic.PAYMENT_DONE[action])


def on_phone_save(where: str) -> None:
    """The phone the panel asked for: send the same change again with it."""
    waiting = st.session_state.get(PAY_PHONE) or {}
    phone = logic.clean_phone(st.session_state.get(f"pay_phone_{where}"))
    if phone is None:
        _pay_say(where, "error", PHONE_WRONG)
    elif "action" in waiting:
        on_payment(waiting["id"], waiting["action"], where, phone)
    elif "items" in waiting:
        _send_filters(waiting["id"], where, waiting["items"], phone)
    else:
        _send_price(waiting["id"], where, waiting["price"], phone)


def on_phone_cancel() -> None:
    st.session_state.pop(PAY_PHONE, None)


def on_undo_ask(service_id: int) -> None:
    st.session_state[PAY_UNDO] = service_id


def on_undo_cancel() -> None:
    st.session_state.pop(PAY_UNDO, None)


def on_price_open(service_id: int, where: str, price: int | None) -> None:
    on_price_close()
    st.session_state[PAY_EDIT] = service_id
    st.session_state[f"pay_price_{where}"] = logic.price_input_text(price)


def on_price_first(service_id: int, where: str) -> None:
    """Open the empty price field because «Төлсөн» needs it."""
    on_price_open(service_id, where, None)
    st.session_state[PAY_FIRST] = service_id


def on_price_close() -> None:
    """Close the open price field or the filters: only one of them is open at a time."""
    for key in (PAY_EDIT, PAY_ASK, PAY_TYPED, PAY_FIRST, PAY_FILTERS, PAY_FILTERS_ASK):
        st.session_state.pop(key, None)


def on_price_ask_close() -> None:
    """«Үнэ засах»: back to the field, nothing saved."""
    st.session_state.pop(PAY_ASK, None)


def open_price_question(where: str) -> dict | None:
    """The open question of this price field; dropped when the price was edited after it was asked."""
    ask = st.session_state.get(PAY_ASK)
    if ask is None or ask["where"] != where:
        return None
    if logic.parse_price(st.session_state.get(f"pay_price_{where}"))[0] != ask["value"]:
        on_price_ask_close()
        return None
    return ask


def on_price_typed() -> None:
    """The price field was edited: from now on it holds what a person typed, not the stored price."""
    st.session_state[PAY_TYPED] = True


def price_total(typed: int | None) -> int | None:
    """What «Хадгалах» will save. A stored price nobody edited stays as it is: converting 5 000₮ again
    would make it 5 000 000₮."""
    return logic.service_total(typed) if st.session_state.get(PAY_TYPED) else typed


def on_price_save(service_id: int, where: str, kept: int | None = None) -> dict | None:
    """PUT /services/{id}/price; the saved service, or None when nothing was saved. An empty field clears the price. A typed total of
    10 000-99 999 is asked about first; ``kept`` = that number, confirmed with «Тийм, 85 000₮»."""
    value, error = logic.parse_price(st.session_state.get(f"pay_price_{where}"))
    if error:
        _pay_say(where, "error", error)
        return None
    low = logic.price_question(value) if st.session_state.get(PAY_TYPED) else None
    if low and value != kept:
        st.session_state[PAY_ASK] = {**low, "where": where}
        return None
    return _send_price(service_id, where, price_total(value))


def save_first_price(service_id: int, where: str, kept: int | None = None) -> int | None:
    """Save the price that «Төлсөн» waits for. What is owed now, with the filters (0 = free, already «Төлсөн»), or None when
    nothing was saved: empty, not a number, a question is open, or the API refused."""
    value, error = logic.parse_price(st.session_state.get(f"pay_price_{where}"))
    if value is None and not error:
        _pay_say(where, "error", PRICE_NEEDED)
        return None
    saved = on_price_save(service_id, where, kept)
    return logic.amount_owed(saved) if saved else None


def on_price_then_paid(service_id: int, where: str, kept: int | None = None) -> None:
    """Card / dashboard: the price first, then the «Төлсөн» that was pressed."""
    if save_first_price(service_id, where, kept):  # not for 0: nothing owed, «Төлсөн» by itself
        on_payment(service_id, "paid", where)


def _send_price(service_id: int, where: str, value: int | None, phone: str | None = None) -> dict | None:
    """PUT the full amount (already converted); the saved service, None = refused."""
    st.session_state.pop(PAY_PHONE, None)
    try:
        saved = api_client.set_price(service_id, value, phone)
    except api_client.ApiError as exc:
        if logic.phone_is_needed(exc.status, exc.detail):  # 0₮ became a debt
            st.session_state[PAY_PHONE] = {"id": service_id, "where": where, "price": value}
        _pay_say(where, "error", logic.payment_error_text(exc.status, exc.detail))
        return None
    on_price_close()
    _pay_say(where, "success", "Үнийг хадгаллаа." if value is not None else "Үнийг арилгалаа.")
    return saved


# --- Airtable task 5: «Фильтр засах» ---------------------------------------------------------

def on_filters_open(service: dict, where: str) -> None:
    on_price_close()
    filters.load(where, service)
    st.session_state[PAY_FILTERS] = service["id"]


def on_filters_save(service_id: int, where: str) -> None:
    """Check, ask about a price of 1-999₮, then PUT /services/{id}/items."""
    st.session_state.pop(PAY_FILTERS_ASK, None)
    answers = filters.read(where)
    items, errors = logic.filter_items(answers["filter_choice"], answers["filter_rows"])
    if errors:
        _pay_say(where, "error", " ".join(errors))
        return
    ask = filters.question(where)
    if ask:
        st.session_state[PAY_FILTERS_ASK] = ask
        return
    _send_filters(service_id, where, items)


def on_filter_price_ok(service_id: int, where: str, code: str, price: int) -> None:
    """«Тийм, 45₮»."""
    filters.confirm(where, code, price)
    on_filters_save(service_id, where)


def on_filter_price_fix() -> None:
    st.session_state.pop(PAY_FILTERS_ASK, None)


def _send_filters(service_id: int, where: str, items: list[dict], phone: str | None = None) -> None:
    st.session_state.pop(PAY_PHONE, None)
    try:
        api_client.set_filters(service_id, items, phone)
    except api_client.ApiError as exc:
        if logic.phone_is_needed(exc.status, exc.detail):  # a free job became a debt
            st.session_state[PAY_PHONE] = {"id": service_id, "where": where, "items": items}
        _pay_say(where, "error", logic.payment_error_text(exc.status, exc.detail))
        return
    on_price_close()
    _pay_say(where, "success", "Фильтрийг хадгаллаа.")


def filters_editor(service: dict, where: str) -> None:
    """The open «Фильтр засах» with the new total, «Болих» / «Хадгалах» or its question."""
    sid = service["id"]
    if f"flt_choice_{where}" not in st.session_state:  # Streamlit forgets fields that were not on the screen
        filters.load(where, service)
    filters.draw(where)
    answers = filters.read(where)
    filters.total_block(service.get("price_mnt"), logic.filters_sum(answers["filter_choice"], answers["filter_rows"]))
    ask = st.session_state.get(PAY_FILTERS_ASK)
    if ask and ask == filters.question(where):  # dropped when the price was edited meanwhile
        st.warning(ask["text"])
        st.button("Үнэ засах", key=f"pay_flt_fix_{where}", type="primary", width="stretch", on_click=on_filter_price_fix)
        st.button(ask["yes"], key=f"pay_flt_ok_{where}", width="stretch", on_click=on_filter_price_ok,
                  args=(sid, where, ask["code"], ask["value"]))
        return
    with st.container(horizontal=True, key=f"pay_btns_flt_{where}"):
        st.button("Болих", key=f"pay_flt_cancel_{where}", width="stretch", on_click=on_price_close)
        st.button("Хадгалах", key=f"pay_flt_save_{where}", type="primary", width="stretch",
                  on_click=on_filters_save, args=(sid, where))


def show_pay_message(where: str) -> None:
    """The waiting message of this block, once."""
    msg = st.session_state.get(PAY_MSG)
    if msg and msg[0] == where:
        st.session_state.pop(PAY_MSG, None)
        getattr(st, msg[1])(msg[2])


def price_field(sid: int, where: str, save: Callable[..., Any], first: bool = False, filters_mnt: int = 0) -> None:
    """The open price field with «Болих» / «Хадгалах», or its «Үнэ … зөв үү?». ``save`` is called with
    (sid, where[, confirmed number]). ``first`` = «Төлсөн» waits for this price, so it cannot stay empty.
    ``filters_mnt`` = the service's filters, to show the total they make together."""
    st.text_input(logic.SERVICE_PRICE_LABEL, key=f"pay_price_{where}", placeholder=logic.PRICE_HINT, live="100ms",
                  on_change=on_price_typed, help=None if first else "Хоосон бол үнийг арилгана.")
    html_block(f'<div class="sub-note">{logic.SERVICE_PRICE_NOTE}</div>')
    value, error = logic.parse_price(st.session_state.get(f"pay_price_{where}"))
    if error:
        html_block(f'<div class="warn-note">{html.escape(error)}</div>')
    elif value is not None:
        html_block(f'<div class="price-big">{logic.money_text(price_total(value))}</div>')
        filters.total_block(price_total(value), filters_mnt)
    if first:
        html_block(f'<div class="sub-note" style="margin-top:0">{html.escape(logic.PRICE_THEN_PAID)}</div>')
    ask = open_price_question(where)
    if ask:
        st.warning(ask["text"])
        st.button("Үнэ засах", key=f"pay_price_fix_{where}", type="primary", width="stretch",
                  on_click=on_price_ask_close)
        st.button(ask["yes"], key=f"pay_price_ok_{where}", width="stretch",
                  on_click=save, args=(sid, where, ask["value"]))
        return
    with st.container(horizontal=True, key=f"pay_btns_price_{where}"):
        st.button("Болих", key=f"pay_price_cancel_{where}", width="stretch", on_click=on_price_close)
        st.button("Хадгалах", key=f"pay_price_save_{where}", type="primary", width="stretch",
                  on_click=save, args=(sid, where))


def payment_panel(service: dict | None, where: str, due_hours: int = 24, boxed: bool = True) -> bool:
    """Status badge + price + buttons of ONE service (the truck's latest). Nothing for a service saved
    before 9.16b (status null). ``where`` keeps the widget keys apart ("card", "dash"); ``boxed`` False =
    inside another card (no card of its own). Returns True when something was drawn."""
    view = logic.payment_view(service, due_hours)
    msg = st.session_state.get(PAY_MSG)
    if msg and msg[0] == where:
        st.session_state.pop(PAY_MSG, None)
    else:
        msg = None
    if view is None:  # e.g. 409 not_tracked: the reloaded service has no status, the message still shows
        if msg:
            getattr(st, msg[1])(msg[2])
        return False
    sid = service["id"]
    with st.container(key=f"{'card_' if boxed else ''}pay_{where}_box"):
        if msg:
            getattr(st, msg[1])(msg[2])
        note = "".join(f'<div class="note">{html.escape(line)}</div>'
                       for line in (view["split"], view["filters"], view["note"]) if line)
        who = logic.payer_text(service) if view["status"] != "paid" or service.get("payer") == "company" else ""
        note += f'<div class="note">{html.escape(who)}</div>' if who else ""
        html_block(f'<div class="payb"><div class="top"><span class="pill-st" style="color:{view["fg"]};'
                   f'background:{view["bg"]}">{html.escape(view["label"])}</span>'
                   f'<span class="amt">{html.escape(view["price"])}</span></div>{note}</div>')
        waiting = st.session_state.get(PAY_PHONE)
        if waiting and (waiting["id"], waiting["where"]) == (sid, where):
            st.text_input("Жолоочийн утас", key=f"pay_phone_{where}", placeholder="9911 2233", live="100ms")
            with st.container(horizontal=True, key=f"pay_btns_phone_{where}"):
                st.button("Болих", key=f"pay_phone_no_{where}", width="stretch", on_click=on_phone_cancel)
                st.button("Хадгалах", key=f"pay_phone_yes_{where}", type="primary", width="stretch",
                          on_click=on_phone_save, args=(where,))
            return True
        first = st.session_state.get(PAY_FIRST) == sid
        if st.session_state.get(PAY_UNDO) == sid:
            st.warning("«Төлсөн» гэснээ буцаах уу?")
            with st.container(horizontal=True, key=f"pay_btns_undo_{where}"):
                st.button("Үгүй", key=f"pay_undo_no_{where}", width="stretch", on_click=on_undo_cancel)
                st.button("Тийм, буцаах", key=f"pay_undo_yes_{where}", type="primary", width="stretch",
                          on_click=on_payment, args=(sid, "undo_paid", where))
        elif view["actions"] and not first:
            with st.container(horizontal=True, key=f"pay_btns_{where}"):
                for action in view["actions"]:
                    label = logic.PAYMENT_ACTION_LABELS[action]
                    if action == "undo_paid":
                        st.button(label, key=f"pay_{action}_{where}", width="stretch", on_click=on_undo_ask,
                                  args=(sid,), icon=":material/undo:")
                    else:
                        st.button(label, key=f"pay_{action}_{where}", width="stretch",
                                  type="primary" if action == "paid" else "secondary",
                                  on_click=on_payment, args=(sid, action, where))
        if st.session_state.get(PAY_EDIT) == sid:
            price_field(sid, where, on_price_then_paid if first else on_price_save, first,
                        service.get("filters_mnt") or 0)
        elif st.session_state.get(PAY_FILTERS) == sid:
            filters_editor(service, where)
        else:
            st.button("Үнэ засах" if service.get("price_mnt") is not None else "Үнэ оруулах",
                      key=f"pay_price_open_{where}", type="tertiary", icon=":material/edit:",
                      on_click=on_price_open, args=(sid, where, service.get("price_mnt")))
            if service.get("filters_supplied") is not None:  # not for a service saved before Airtable task 5
                st.button("Фильтр засах", key=f"pay_flt_open_{where}", type="tertiary", icon=":material/edit:",
                          on_click=on_filters_open, args=(service, where))
    return True
