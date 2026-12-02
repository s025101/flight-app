import os
import math
import time
import threading
import requests
from flask import Flask, render_template, jsonify, request
from datetime import datetime

app = Flask(__name__, static_folder='web', static_url_path='/web')

# 設定（環境変数から取得。デフォルトは福岡周辺）
LAT = float(os.environ.get("LATITUDE", "33.5"))
LON = float(os.environ.get("LONGITUDE", "130.33"))
RADIUS_NM = float(os.environ.get("RADIUS_NM", "10"))
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "Flight-Alert")

# OpenSkyの認証情報（任意）
OPENSKY_USER = os.environ.get("OPENSKY_USER", None)
OPENSKY_PASS = os.environ.get("OPENSKY_PASS", None)

# 一度通知した機体を記憶するセット
notified_aircraft = set()

# 航空会社のICAO3レターコード辞書
AIRLINE_DICT = {
    "JAL": "日本航空 (JAL)",
    "ANA": "全日空 (ANA)",
    "SKY": "スカイマーク",
    "APJ": "Peach",
    "JJP": "ジェットスター・ジャパン",
    "SFJ": "スターフライヤー",
    "SNJ": "ソラシドエア",
    "ADO": "AIRDO",
    "FDA": "フジドリームエアラインズ",
    "KAL": "大韓航空",
    "AAR": "アシアナ航空",
    "JNA": "ジンエアー",
    "TWB": "ティーウェイ航空",
    "JJA": "チェジュ航空",
    "EOK": "エアロK",
    "EVA": "エバー航空",
    "CAL": "チャイナエアライン",
    "CPA": "キャセイパシフィック航空",
    "THA": "タイ国際航空",
    "SIA": "シンガポール航空",
    "HVN": "ベトナム航空",
    "VJC": "ベトジェットエア",
    "MAS": "マレーシア航空",
    "AXM": "エアアジア",
    "UPS": "UPS航空 (貨物)",
    "FDX": "フェデックス (貨物)",
}

# 空港座標リストや天気アイコン等はそのまま維持
AIRPORT_COORDS = {
    "福岡": {"lat": 33.5859, "lon": 130.4507},
    "羽田": {"lat": 35.5494, "lon": 139.7798},
    "成田": {"lat": 35.7647, "lon": 140.3863},
    "新千歳": {"lat": 42.7752, "lon": 141.6923},
    "伊丹": {"lat": 34.7855, "lon": 135.4382},
    "関西": {"lat": 34.4320, "lon": 135.2304},
    "那覇": {"lat": 26.1958, "lon": 127.6458},
}

WEATHER_ICONS = {
    0: "☀️", 1: "🌤️", 2: "⛅", 3: "☁️",
    45: "🌫️", 61: "☔", 71: "❄️", 80: "🌦️", 95: "⚡"
}

flight_data = {
    "gate": "82",
    "title_ja": "搭乗中",
    "title_en": "NOW BOARDING",
    "destination_ja": "福江",
    "destination_en": "GOTO FUKUE",
    "airline_code": "ORC",
    "flight_no": "ORC97",
    "co_airline_code": "ANA",
    "co_flight_no": "ANA4697",
    "departure_time": "9:35",
    "changed_time": "9:45",
    "boarding_time": "9:15",
    "weather_icon": "☀️",
    "weather_temp": "21°C",
    "weather_date": datetime.now().strftime("%m月%d日"),
    "notice_message": "おくれ（使用機到着遅れのため）"
}

def parse_flight_info(callsign):
    callsign = callsign.strip().upper()
    if len(callsign) >= 4 and callsign[:3].isalpha():
        icao_code = callsign[:3]
        flight_num = callsign[3:]
        airline_name = AIRLINE_DICT.get(icao_code, f"その他 ({icao_code})")
        return airline_name, flight_num
    return "その他 / プライベート機", callsign

def check_flights():
    global notified_aircraft
    print("✈️ 航空機監視スレッドを開始しました（OpenSky・統合版）。", flush=True)
    
    lat_delta = RADIUS_NM / 60.0
    lon_delta = RADIUS_NM / (60.0 * math.cos(math.radians(LAT)))
    
    lamin = LAT - lat_delta
    lamax = LAT + lat_delta
    lomin = LON - lon_delta
    lomax = LON + lon_delta

    auth = (OPENSKY_USER, OPENSKY_PASS) if OPENSKY_USER and OPENSKY_PASS else None

    while True:
        try:
            url = f"https://opensky-network.org/api/states/all?lamin={lamin}&lamax={lamax}&lomin={lomin}&lomax={lomax}"
            response = requests.get(url, auth=auth, timeout=15)
            
            if response.status_code == 200:
                data = response.json()
                states = data.get("states", []) or []
                print(f"📡 API取得成功: 指定範囲内に {len(states)} 機を検出中（緯度:{LAT}, 経度:{LON}）", flush=True)
                
                current_batch = set()
                for s in states:
                    hex_id = s[0]
                    raw_flight = (s[1] or "").strip()
                    on_ground = s[8]
                    
                    if on_ground:
                        continue
                        
                    alt_m = s[7]
                    alt_ft = int(alt_m * 3.28084) if alt_m is not None else "不明"
                    
                    if hex_id:
                        current_batch.add(hex_id)
                        
                        if hex_id not in notified_aircraft:
                            airline, flight_num = parse_flight_info(raw_flight) if raw_flight else ("不明", "不明")
                            display_flight = f"{airline} {flight_num}便" if raw_flight else "便名不明"
                            fr24_url = f"https://www.flightradar24.com/{raw_flight}" if raw_flight else "https://www.flightradar24.com/"
                            
                            msg = f"航空会社: {airline}\n便名: {flight_num}\n高度: {alt_ft} ft"
                            
                            ntfy_res = requests.post(
                                f"https://ntfy.sh/{NTFY_TOPIC}",
                                data=msg.encode("utf-8"),
                                headers={
                                    "Title": f"✈️ 上空通過: {display_flight}",
                                    "Click": fr24_url,
                                    "Priority": "default"
                                }
                            )
                            print(f"🚀 通知送信実行: {display_flight} (ステータス: {ntfy_res.status_code})", flush=True)
                            notified_aircraft.add(hex_id)
                
                notified_aircraft = notified_aircraft.intersection(current_batch)
                
            elif response.status_code == 429:
                print("⚠️ API制限（429）を検知しました。2分間待機します...", flush=True)
                time.sleep(120)
            else:
                print(f"⚠️ APIエラー: ステータスコード {response.status_code}", flush=True)
                
        except Exception as e:
            print(f"❌ エラー発生: {e}", flush=True)
            
        time.sleep(60)

@app.route('/')
def index():
    return render_template('main.html')

@app.route('/api/flight-data', methods=['GET'])
def get_flight_data():
    return jsonify(flight_data)

@app.route('/api/update-flight-data', methods=['POST'])
def update_flight_data():
    global flight_data
    req_data = request.get_json()
    if req_data:
        flight_data.update(req_data)
    return jsonify(flight_data)

@app.route('/api/weather', methods=['GET'])
def get_weather():
    dest = request.args.get('destination', '福岡')
    coords = AIRPORT_COORDS.get(dest, AIRPORT_COORDS["福岡"])
    
    try:
        url = f"https://api.open-meteo.com/v1/forecast?latitude={coords['lat']}&longitude={coords['lon']}&current_weather=true"
        response = requests.get(url, timeout=5)
        data = response.json()
        
        if "current_weather" in data:
            current = data["current_weather"]
            temp = f"{round(current['temperature'])}°C"
            weather_code = current.get("weathercode", 0)
            icon = WEATHER_ICONS.get(weather_code, "☀️")
            return jsonify({"icon": icon, "temp": temp})
    except Exception as e:
        print("天気API取得エラー:", e)
        
    return jsonify({"icon": "☀️", "temp": "--°C"})

@app.route('/api/fetch-live-flight', methods=['POST'])
def fetch_live_flight():
    return jsonify({"status": "ok", "message": "OpenSky background monitoring active"})

def run_background_checker():
    thread = threading.Thread(target=check_flights, daemon=True)
    thread.start()

if __name__ == '__main__':
    run_background_checker()
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port, debug=True)
