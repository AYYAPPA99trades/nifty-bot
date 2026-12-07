import os
import sys
import json
import time
import smtplib
from datetime import datetime, date, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email import encoders

import pytz
import yfinance as yf
import pandas as pd
import numpy as np
import ta
import requests
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors

STATE_FILE = "trade_state.json"
DATA_LOG_FILE = "trade_history.json"

ADMIN_EMAIL_ADDRESS = "Shinos99@gmail.com"
ADMIN_EMAIL_PASSWORD = "Qm1mu8xU"

# Active Bot Token
TELEGRAM_TOKENS = [
    "8830008372:AAGaq16u0STxZR1Z9q3qO5Lr1MQD288_9pc"
]

# Admin, Secondary & SAS VIP ALERTS Group
TELEGRAM_CHAT_IDS = [
    "8996427731",
    "6789591588",
    "-1004399032148"
]

IST = pytz.timezone('Asia/Kolkata')
TARGET_PTS = 30.0
SL_PTS = 30.0
NIFTY_LOT_SIZE = 65

def send_telegram(message, admin_only=False):
    target_chats = [TELEGRAM_CHAT_IDS[0]] if admin_only else TELEGRAM_CHAT_IDS
    formatted_msg = f"⚡ *SAS VIP ALERT* ⚡\n\n{message}"
    for token in TELEGRAM_TOKENS:
        for cid in target_chats:
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            payload = {
                "chat_id": cid,
                "text": formatted_msg,
                "parse_mode": "Markdown"
            }
            try:
                res = requests.post(url, json=payload, timeout=12)
                res_data = res.json()
                if not res_data.get("ok"):
                    print(f"Telegram dispatch failed for {cid}: {res_data.get('description')}")
                else:
                    print(f"Telegram alert sent to {cid}")
            except Exception as e:
                print(f"Telegram Error for {cid}: {e}")

def send_telegram_file(file_path, caption):
    caption_text = f"📊 *SAS VIP ALERT*\n{caption}"
    for token in TELEGRAM_TOKENS:
        for cid in TELEGRAM_CHAT_IDS:
            url = f"https://api.telegram.org/bot{token}/sendDocument"
            post_data = {
                "chat_id": cid,
                "caption": caption_text,
                "parse_mode": "Markdown"
            }
            try:
                with open(file_path, 'rb') as f:
                    requests.post(url, data=post_data, files={'document': f}, timeout=25)
            except Exception as e:
                print(f"Telegram File Send Error: {e}")

def send_email_with_pdf(file_path, subject):
    msg = MIMEMultipart()
    msg['From'] = ADMIN_EMAIL_ADDRESS
    msg['To'] = ADMIN_EMAIL_ADDRESS
    msg['Subject'] = f"SAS VIP ALERT - {subject}"
    msg.attach(MIMEText("Please find attached the trading performance report.", 'plain'))
    try:
        with open(file_path, 'rb') as attachment:
            part = MIMEBase('application', 'octet-stream')
            part.set_payload(attachment.read())
            encoders.encode_base64(part)
            part.add_header('Content-Disposition', f'attachment; filename="{os.path.basename(file_path)}"')
            msg.attach(part)
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(ADMIN_EMAIL_ADDRESS, ADMIN_EMAIL_PASSWORD)
        server.sendmail(ADMIN_EMAIL_ADDRESS, ADMIN_EMAIL_ADDRESS, msg.as_string())
        server.quit()
    except Exception as e:
        print(f"Email Dispatch Error: {e}")

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "trade": None,
        "sr_sent": False,
        "heartbeat_sent": False,
        "last_signal_time": "",
        "today_trade_count": 0,
        "last_trade_date": ""
    }

def save_state(state):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=4)
    except Exception as e:
        print(f"State Save Error: {e}")

def log_trade(trade_record):
    trades = []
    if os.path.exists(DATA_LOG_FILE):
        try:
            with open(DATA_LOG_FILE, "r") as f:
                trades = json.load(f)
        except Exception:
            trades = []
    trades.append(trade_record)
    try:
        with open(DATA_LOG_FILE, "w") as f:
            json.dump(trades, f, indent=4)
    except Exception as e:
        print(f"Log Save Error: {e}")

def get_daily_levels():
    try:
        df = yf.download('^NSEI', period='5d', interval='1d', progress=False)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        prev = df.iloc[-2]
        h, l, c = prev['High'], prev['Low'], prev['Close']
        pivot = (h + l + c) / 3
        r1 = (2 * pivot) - l
        s1 = (2 * pivot) - h
        r2 = pivot + (h - l)
        s2 = pivot - (h - l)
        return round(pivot, 2), round(r1, 2), round(r2, 2), round(s1, 2), round(s2, 2)
    except Exception as e:
        print(f"Pivot calculation error: {e}")
        return 0.0, 0.0, 0.0, 0.0, 0.0

def calculate_heikin_ashi(df):
    ha_df = pd.DataFrame(index=df.index)
    ha_df['Close'] = (df['Open'] + df['High'] + df['Low'] + df['Close']) / 4.0

    ha_open = [df['Open'].iloc[0]]
    for i in range(1, len(df)):
        ha_open.append((ha_open[i-1] + ha_df['Close'].iloc[i-1]) / 2.0)
    ha_df['Open'] = ha_open

    ha_df['High'] = pd.concat([df['High'], ha_df['Open'], ha_df['Close']], axis=1).max(axis=1)
    ha_df['Low'] = pd.concat([df['Low'], ha_df['Open'], ha_df['Close']], axis=1).min(axis=1)
    return ha_df

def generate_pdf(report_type="Daily"):
    today_str = datetime.now(IST).strftime("%Y-%m-%d")
    pdf_filename = f"{report_type}_Report_{today_str}.pdf"
    trades = []
    if os.path.exists(DATA_LOG_FILE):
        with open(DATA_LOG_FILE, "r") as f:
            all_trades = json.load(f)
            if report_type == "Daily":
                trades = [t for t in all_trades if t.get('date') == today_str]
            else:
                curr_month = datetime.now(IST).strftime("%Y-%m")
                trades = [t for t in all_trades if str(t.get('date', '')).startswith(curr_month)]

    doc = SimpleDocTemplate(pdf_filename, pagesize=letter)
    styles = getSampleStyleSheet()
    elements = [
        Paragraph("<b>SAS VIP ALERT</b>", styles['Title']),
        Paragraph(f"<b>{report_type} Performance Report ({today_str})</b>", styles['Heading
