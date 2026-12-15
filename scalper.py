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
NIFTY_LOT_SIZE = 65

# 5-Min ATR Multipliers & Safety Caps (Points)
ATR_TARGET_MULT = 2.0
ATR_SL_MULT = 1.5
MIN_SL_PTS = 15.0
MAX_SL_PTS = 45.0
MIN_TGT_PTS = 20.0
MAX_TGT_PTS = 60.0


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
                    print(f"Telegram failed for {cid}: {res_data.get('description')}")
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
    body_txt = "Please find attached the trading performance report."
    msg.attach(MIMEText(body_txt, 'plain'))
    try:
        with open(file_path, 'rb') as attachment:
            part = MIMEBase('application', 'octet-stream')
            part.set_payload(attachment.read())
            encoders.encode_base64(part)
            fname = os.path.basename(file_path)
            part.add_header('Content-Disposition', f'attachment; filename="{fname}"')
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
        print(f"Pivot error: {e}")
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


def get_atr_targets(atr_val):
    if pd.isna(atr_val) or atr_val <= 0:
        atr_val = 18.0
    raw_sl = round(atr_val * ATR_SL_MULT, 2)
    raw_tgt = round(atr_val * ATR_TARGET_MULT, 2)
    sl_pts = max(MIN_SL_PTS, min(MAX_SL_PTS, raw_sl))
    tgt_pts = max(MIN_TGT_PTS, min(MAX_TGT_PTS, raw_tgt))
    return round(tgt_pts, 2), round(sl_pts, 2)


def generate_pdf(report_type="Daily"):
    today_str = datetime.now(IST).strftime("%Y-%m-%d")
    pdf_filename = f"{report_type}_Report_{today_str}.pdf"
    trades = []
    if os.path.exists(DATA_LOG_FILE):
        with open(DATA_LOG_FILE, "r") as f:
            all_trades = json.load(f)
            if report_type == "Daily":
                for t in all_trades:
                    if t.get('date') == today_str:
                        trades.append(t)
            else:
                curr_month = datetime.now(IST).strftime("%Y-%m")
                for t in all_trades:
                    if str(t.get('date', '')).startswith(curr_month):
                        trades.append(t)

    doc = SimpleDocTemplate(pdf_filename, pagesize=letter)
    styles = getSampleStyleSheet()
    title_p = Paragraph("<b>SAS VIP ALERT</b>", styles['Title'])
    sub_txt = f"<b>{report_type} Performance Report ({today_str})</b>"
    sub_p = Paragraph(sub_txt, styles['Heading2'])
    elements = [title_p, sub_p, Spacer(1, 15)]

    table_data = [["Time", "Type", "Entry", "Exit", "Status / Reason", "P&L (Pts)"]]
    total_pts = 0.0
    for t in trades:
        entry = float(t.get('entry', 0.0))
        exit_p = float(t.get('exit', 0.0))
        if t.get('type') == 'BUY':
            pnl = round(exit_p - entry, 2)
        else:
            pnl = round(entry - exit_p, 2)
        total_pts += pnl
        table_data.append([
            t.get('time', ''),
            t.get('type', ''),
            f"{entry:.2f}",
            f"{exit_p:.2f}",
            t.get('reason', ''),
            f"{pnl:+} pts"
        ])

    net_pts = round(total_pts, 2)
    net_inr = round(net_pts * NIFTY_LOT_SIZE, 2)

    if net_inr > 0:
        pnl_lbl = f"Net Profit (Lot: {NIFTY_LOT_SIZE})"
        row_bg = colors.HexColor("#E8F8F5")
    elif net_inr < 0:
        pnl_lbl = f"Net Loss (Lot: {NIFTY_LOT_SIZE})"
        row_bg = colors.HexColor("#FDEDEC")
    else:
        pnl_lbl = f"Net P&L (Lot: {NIFTY_LOT_SIZE})"
        row_bg = colors.HexColor("#ECF0F1")

    table_data.append(["", "", "", "", "Net Points P&L", f"{net_pts:+} pts"])
    table_data.append(["", "", "", "", pnl_lbl, f"Rs. {net_inr:+,.2f}"])

    col_w = [55, 50, 65, 65, 175, 85]
    table = Table(table_data, colWidths=col_w)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#2C3E50")),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('BACKGROUND', (0, -2), (-1, -2), colors.HexColor("#ECF0F1")),
        ('FONTNAME', (0, -2), (-1, -2), 'Helvetica-Bold'),
        ('BACKGROUND', (0, -1), (-1, -1), row_bg),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold')
    ]))
    elements.append(table)
    doc.build(elements)
    return pdf_filename


def is_monthly_expiry_today():
    today = datetime.now(IST).date()
    days_left = 31 - today.day
    if days_left <= 7:
        for d in range(1, days_left + 1):
            future_day = today + timedelta(days=d)
            if future_day.month == today.month and future_day.weekday() == 3:
                return False
        if today.weekday() in [1, 2, 3]:
            return True
    return False


def run_trading_bot():
    state = load_state()
    now_ist = datetime.now(IST)
    today_date_str = now_ist.strftime("%Y-%m-%d")
    current_time_str = now_ist.strftime("%H:%M")
    start_time_display = now_ist.strftime("%I:%M %p")

    # 1. Admin Startup Alert
    start_msg = (
        f"🤖 *SAS VIP ALERT STARTED*\n"
        f"Time: `{start_time_display}` IST\n"
        f"Date: `{today_date_str}`\n"
        f"Checking Market Session Hours..."
    )
    send_telegram(start_msg, admin_only=True)
    print(f"Startup alert dispatched to Admin at {start_time_display}...")

    # 2. Weekend Auto Shutdown
    if now_ist.weekday() >= 5:
        weekend_msg = (
            f"🏖️ *WEEKEND EXIT*\n"
            f"Time: `{start_time_display}` IST\n"
            f"Today is market holiday (Weekend). Bot shutting down."
        )
        send_telegram(weekend_msg, admin_only=True)
        print("Weekend detected. Shutting down bot.")
        time.sleep(5)
        sys.exit(0)

    # 3. Off-Hours Auto Shutdown (Outside 09:10 AM - 03:15 PM)
    if not ("09:10" <= current_time_str <= "15:15"):
        off_time_msg = (
            f"⏰ *OFF-HOURS AUTO SHUTDOWN*\n"
            f"Current Time: `{start_time_display}` IST\n"
            f"Trading Session: `09:15 AM - 03:12 PM`\n"
            f"Market session time allathathinaal bot exit aavunnu."
        )
        send_telegram(off_time_msg, admin_only=True)
        print("Out of trading window (09:10 - 15:15). Bot exited.")
        time.sleep(5)
        sys.exit(0)

    # Session active confirmation alert
    active_msg = (
        f"🟢 *TRADING SESSION ACTIVE*\n"
        f"Strategy: SAS VIP ALERT (5-Min Reversal + ATR)\n"
        f"Scanning signals from 09:30 AM till 03:00 PM."
    )
    send_telegram(active_msg, admin_only=True)

    if state.get("last_trade_date") != today_date_str:
        state["today_trade_count"] = 0
        state["last_trade_date"] = today_date_str
        state["sr_sent"] = False
        save_state(state)

    report_sent_today = False

    while True:
        now = datetime.now(IST)
        current_time_str = now.strftime("%H:%M")

        if now.weekday() >= 5:
            time.sleep(60)
            continue

        # 09:25 AM Support & Resistance Levels
        if current_time_str >= "09:25" and not state.get("sr_sent"):
            p, r1, r2, s1, s2 = get_daily_levels()
            if p > 0:
                msg = (
                    f"📈 *NIFTY 50 DAILY LEVELS*\n\n"
                    f"🔴 Resistance 2 (R2): `{r2}`\n"
                    f"🔴 Resistance 1 (R1): `{r1}`\n"
                    f"⚪ Pivot Point: `{p}`\n"
                    f"🟢 Support 1 (S1): `{s1}`\n"
                    f"🟢 Support 2 (S2): `{s2}`"
                )
                send_telegram(msg, admin_only=False)
                state["sr_sent"] = True
                save_state(state)

        # Strict 09:30 AM to 03:00 PM - Signal tracking window (5-Minute Chart)
        if "09:30" <= current_time_str < "15:00":
            try:
                df = yf.download('^NSEI', period='5d', interval='5m', progress=False)
                if not df.empty and len(df) >= 30:
                    if isinstance(df.columns, pd.MultiIndex):
                        df.columns = df.columns.get_level_values(0)

                    if df.index.tz is None:
                        df.index = df.index.tz_localize('UTC').tz_convert(IST)
                    else:
                        df.index = df.index.tz_convert(IST)

                    candle_dt = df.index[-1]
                    candle_date_str = candle_dt.strftime("%Y-%m-%d")
                    candle_time_str = candle_dt.strftime("%H:%M")

                    ha_df = calculate_heikin_ashi(df)
                    df['ema_21'] = ta.trend.ema_indicator(df['Close'], window=21)
                    atr_obj = ta.volatility.AverageTrueRange(
                        high=df['High'], low=df['Low'], close=df['Close'], window=14
                    )
                    df['atr_14'] = atr_obj.average_true_range()

                    curr_ha = ha_df.iloc[-1]
                    prev_ha_1 = ha_df.iloc[-2]
                    prev_ha_2 = ha_df.iloc[-3]
                    prev_ha_3 = ha_df.iloc[-4]

                    curr_raw = df.iloc[-1]
                    prev_raw = df.iloc[-2]

                    ltp = round(curr_raw['Close'], 2)
                    prev_ltp = round(prev_raw['Close'], 2)
                    ema_21_val = round(curr_raw['ema_21'], 2)
                    prev_ema_21 = round(prev_raw['ema_21'], 2)
                    atr_val = round(curr_raw['atr_14'], 2)
                    bar_time = str(candle_dt)

                    is_valid_signal_time = (
                        "09:30" <= current_time_str < "15:00"
                        and candle_date_str == today_date_str
                        and "09:30" <= candle_time_str < "15:00"
                    )

                    # 3 Consecutive Candles Check for Trend Reversal
                    prev_3_red = (
                        prev_ha_1['Close'] <= prev_ha_1['Open']
                        and prev_ha_2['Close'] <= prev_ha_2['Open']
                        and prev_ha_3['Close'] <= prev_ha_3['Open']
                    )
                    prev_3_green = (
                        prev_ha_1['Close'] >= prev_ha_1['Open']
                        and prev_ha_2['Close'] >= prev_ha_2['Open']
                        and prev_ha_3['Close'] >= prev_ha_3['Open']
                    )

                    # 21 EMA Crossover Check
                    bullish_ema_cross = (ltp > ema_21_val) and (
                        prev_ltp <= prev_ema_21 or prev_ha_1['Close'] <= prev_ema_21
                    )
                    bearish_ema_cross = (ltp < ema_21_val) and (
                        prev_ltp >= prev_ema_21 or prev_ha_1['Close'] >= prev_ema_21
                    )

                    # Bullish & Bearish Reversal Triggers
                    buy_trigger = (
                        is_valid_signal_time
                        and curr_ha['Close'] > curr_ha['Open']
                        and np.isclose(curr_ha['Low'], curr_ha['Open'], atol=2.5)
                        and prev_3_red
                        and bullish_ema_cross
                        and state.get("last_signal_time") != bar_time
                    )

                    sell_trigger = (
                        is_valid_signal_time
                        and curr_ha['Close'] < curr_ha['Open']
                        and np.isclose(curr_ha['High'], curr_ha['Open'], atol=2.5)
                        and prev_3_green
                        and bearish_ema_cross
                        and state.get("last_signal_time") != bar_time
                    )

                    # Opposite Reversal Exit Conditions (Early Protection)
                    opp_bearish_exit = (
                        curr_ha['Close'] < curr_ha['Open']
                        and ltp < ema_21_val
                        and prev_ha_1['Close'] < prev_ha_1['Open']
                    )
                    opp_bullish_exit = (
                        curr_ha['Close'] > curr_ha['Open']
                        and ltp > ema_21_val
                        and prev_ha_1['Close'] > prev_ha_1['Open']
                    )

                    trade = state.get("trade")

                    # ----- ACTIVE TRADE MONITORING (ATR TGT / ATR SL / OPPOSITE REVERSAL) -----
                    if trade:
                        if trade['type'] == "BUY":
                            if ltp >= trade['target']:
                                pnl = round(ltp - trade['entry'], 2)
                                log_trade({
                                    "date": today_date_str,
                                    "time": current_time_str,
                                    "type": "BUY",
                                    "entry": trade['entry'],
                                    "exit": ltp,
                                    "reason": f"ATR Target Hit (+{trade.get('tgt_pts', 0)})",
                                    "pnl": pnl
                                })
                                state['trade'] = None
                                save_state(state)
                                target_msg = (
                                    f"🎯 *ATR TARGET HIT (BUY)*\n\n"
                                    f"💰 Exit Price: `{ltp}`\n"
                                    f"📈 PnL: `+{pnl} pts` 🚀"
                                )
                                send_telegram(target_msg)

                            elif ltp <= trade['sl']:
                                pnl = round(ltp - trade['entry'], 2)
                                log_trade({
                                    "date": today_date_str,
                                    "time": current_time_str,
                                    "type": "BUY",
                                    "entry": trade['entry'],
                                    "exit": ltp,
                                    "reason": f"ATR Stop Loss (-{trade.get('sl_pts', 0)})",
                                    "pnl": pnl
                                })
                                state['trade'] = None
                                save_state(state)
                                sl_msg = (
                                    f"🛑 *ATR STOP LOSS HIT (BUY)*\n\n"
                                    f"Exit Price: `{ltp}`\n"
                                    f"📉 PnL: `{pnl} pts`"
                                )
                                send_telegram(sl_msg)

                            elif opp_bearish_exit or sell_trigger:
                                pnl = round(ltp - trade['entry'], 2)
                                log_trade({
                                    "date": today_date_str,
                                    "time": current_time_str,
                                    "type": "BUY",
                                    "entry": trade['entry'],
                                    "exit": ltp,
                                    "reason": "Opposite Trend Reversal Exit",
                                    "pnl": pnl
                                })
                                state['trade'] = None
                                save_state(state)
                                rev_msg = (
                                    f"🔄 *TREND REVERSAL EXIT (BUY CLOSED)*\n\n"
                                    f"💰 Exit Price: `{ltp}`\n"
                                    f"📊 PnL: `{pnl:+} pts`"
                                )
                                send_telegram(rev_msg)

                        elif trade['type'] == "SELL":
                            if ltp <= trade['target']:
                                pnl = round(trade['entry'] - ltp, 2)
                                log_trade({
                                    "date": today_date_str,
                                    "time": current_time_str,
                                    "type": "SELL",
                                    "entry": trade['entry'],
                                    "exit": ltp,
                                    "reason": f"ATR Target Hit (+{trade.get('tgt_pts', 0)})",
                                    "pnl": pnl
                                })
                                state['trade'] = None
                                save_state(state)
                                target_msg = (
                                    f"🎯 *ATR TARGET HIT (SELL)*\n\n"
                                    f"💰 Exit Price: `{ltp}`\n"
                                    f"📈 PnL: `+{pnl} pts` 🚀"
                                )
                                send_telegram(target_msg)

                            elif ltp >= trade['sl']:
                                pnl = round(trade['entry'] - ltp, 2)
                                log_trade({
                                    "date": today_date_str,
                                    "time": current_time_str,
                                    "type": "SELL",
                                    "entry": trade['entry'],
                                    "exit": ltp,
                                    "reason": f"ATR Stop Loss (-{trade.get('sl_pts', 0)})",
                                    "pnl": pnl
                                })
                                state['trade'] = None
                                save_state(state)
                                sl_msg = (
                                    f"🛑 *ATR STOP LOSS HIT (SELL)*\n\n"
                                    f"Exit Price: `{ltp}`\n"
                                    f"📉 PnL: `{pnl} pts`"
                                )
                                send_telegram(sl_msg)

                            elif opp_bullish_exit or buy_trigger:
                                pnl = round(trade['entry'] - ltp, 2)
                                log_trade({
                                    "date": today_date_str,
                                    "time": current_time_str,
                                    "type": "SELL",
                                    "entry": trade['entry'],
                                    "exit": ltp,
                                    "reason": "Opposite Trend Reversal Exit",
                                    "pnl": pnl
                                })
                                state['trade'] = None
                                save_state(state)
                                rev_msg = (
                                    f"🔄 *TREND REVERSAL EXIT (SELL CLOSED)*\n\n"
                                    f"💰 Exit Price: `{ltp}`\n"
                                    f"📊 PnL: `{pnl:+} pts`"
                                )
                                send_telegram(rev_msg)

                    # ----- ENTRY TRIGGER (INCLUDES STOP & REVERSE) -----
                    if state.get("trade") is None and is_valid_signal_time:
                        if buy_trigger:
                            tgt_pts, sl_pts = get_atr_targets(atr_val)
                            target = round(ltp + tgt_pts, 2)
                            sl = round(ltp - sl_pts, 2)
                            state['trade'] = {
                                "type": "BUY",
                                "entry": ltp,
                                "target": target,
                                "sl": sl,
                                "tgt_pts": tgt_pts,
                                "sl_pts": sl_pts
                            }
                            state['last_signal_time'] = bar_time
                            state['today_trade_count'] = state.get("today_trade_count", 0) + 1
                            save_state(state)
                            trade_no = state['today_trade_count']
                            b_msg = (
                                f"🟢 *5M REVERSAL: BUY NIFTY (#{trade_no})*\n\n"
                                f"🔹 Entry Price: `{ltp}`\n"
                                f"🎯 ATR Target (+{tgt_pts}): `{target}`\n"
                                f"🛑 ATR Stop Loss (-{sl_pts}): `{sl}`\n"
                                f"📐 ATR(14): `{atr_val}` | Strategy: SAS VIP ALERT"
                            )
                            send_telegram(b_msg)

                        elif sell_trigger:
                            tgt_pts, sl_pts = get_atr_targets(atr_val)
                            target = round(ltp - tgt_pts, 2)
                            sl = round(ltp + sl_pts, 2)
                            state['trade'] = {
                                "type": "SELL",
                                "entry": ltp,
                                "target": target,
                                "sl": sl,
                                "tgt_pts": tgt_pts,
                                "sl_pts": sl_pts
                            }
                            state['last_signal_time'] = bar_time
                            state['today_trade_count'] = state.get("today_trade_count", 0) + 1
                            save_state(state)
                            trade_no = state['today_trade_count']
                            s_msg = (
                                f"🔴 *5M REVERSAL: SELL NIFTY (#{trade_no})*\n\n"
                                f"🔹 Entry Price: `{ltp}`\n"
                                f"🎯 ATR Target (-{tgt_pts}): `{target}`\n"
                                f"🛑 ATR Stop Loss (+{sl_pts}): `{sl}`\n"
                                f"📐 ATR(14): `{atr_val}` | Strategy: SAS VIP ALERT"
                            )
                            send_telegram(s_msg)

            except Exception as e:
                print(f"Loop runtime error: {e}")

        # 03:00 PM - Open Positions Auto Square-off Alert
        if current_time_str >= "15:00" and state.get("trade"):
            try:
                df = yf.download('^NSEI', period='1d', interval='1m', progress=False)
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                ltp = round(df.iloc[-1]['Close'], 2)
            except Exception:
                ltp = state['trade']['entry']

            trade = state['trade']
            pnl = round((ltp - trade['entry']) if trade['type'] == "BUY" else (trade['entry'] - ltp), 2)
            log_trade({
                "date": today_date_str,
                "time": current_time_str,
                "type": trade['type'],
                "entry": trade['entry'],
                "exit": ltp,
                "reason": "Intraday Auto Square-off (3:00 PM)",
                "pnl": pnl
            })
            sq_msg = (
                f"⏰ *INTRADAY AUTO-SQUARE OFF (3:00 PM)*\n\n"
                f"📊 Position: `{trade['type']} NIFTY`\n"
                f"🔹 Entry Price: `{trade['entry']}`\n"
                f"💰 Exit Price: `{ltp}`\n"
                f"📈 PnL: `{pnl:+} pts`"
            )
            send_telegram(sq_msg)
            state['trade'] = None
            save_state(state)

        # 03:10 PM - Today's Trade P&L PDF Telegram & Email Alert
        if current_time_str >= "15:10" and not report_sent_today:
            daily_pdf = generate_pdf("Daily")
            send_telegram_file(daily_pdf, "Daily Trading Performance Report (3:10 PM)")
            send_email_with_pdf(daily_pdf, "Daily P&L Report")

            if is_monthly_expiry_today():
                monthly_pdf = generate_pdf("Monthly")
                send_telegram_file(monthly_pdf, "Monthly Expiry Detailed P&L Report")
                send_email_with_pdf(monthly_pdf, "Monthly Expiry Detailed Report")

            report_sent_today = True
            save_state(state)
            print("3:10 PM PDF reports dispatched.")

        # 03:12 PM - Market Closing Shutdown (Safe within GitHub 6-hour limit)
        if current_time_str >= "15:12":
            save_state(state)
            closing_msg = "🛑 *MARKET CLOSE SHUTDOWN (3:12 PM):* Bot & daily report completed."
            send_telegram(closing_msg, admin_only=True)
            print("Today's operations completed at 03:12 PM.")
            break

        time.sleep(15)


if __name__ == "__main__":
    run_trading_bot()
