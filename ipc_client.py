#!/usr/bin/env python3
# ===============================================================
# QoS-LAB ULTIMATE CLIENT (AGGRESSIVE / STRESS TEST MODE)
# ===============================================================

import socket, os, sys, time, subprocess, base64, threading, glob, re

# --- SCAPY KONTROLÜ ---
try:
    from scapy.all import Ether, IP, UDP, Raw, sendp
except ImportError:
    print("HATA: Scapy yüklü değil. 'sudo pip3 install scapy' ile kurun.")
    sys.exit(1)

# --- SABİT AYARLAR ---
SOCKET_PATH = "/tmp/qos_lab.sock"
VETH_IF = "veth0"
TARGET_DIR = "gonderilecekler"

# ===============================================================
#  INTERFACE MAC OKUYUCU (ip link show)
# ===============================================================
def get_iface_mac(ifname: str) -> str:
    """
    Linux'ta 'ip link show <ifname>' çıktısından MAC adresini çeker.
    Örn: 'link/ether fe:42:6a:89:08:35'
    """
    out = subprocess.check_output(["ip", "link", "show", ifname], text=True)
    m = re.search(r"link/ether\s+([0-9a-fA-F:]{17})", out)
    if not m:
        raise RuntimeError(f"MAC bulunamadı: iface={ifname}. 'ip link show {ifname}' çıktısını kontrol et.")
    return m.group(1).lower()

# ===============================================================
#  DOSYA TİPİNE GÖRE DSCP / PORT PROFİLİ
# ===============================================================
def get_file_profile(filename):
    ext = os.path.splitext(filename)[1].lower()
    # VIDEO -> Orta Öncelik (AF41 / DSCP 34)
    if ext in [".mp4", ".avi", ".mkv", ".mov"]:
        return "VIDEO", 34, 5003
    # SES -> En Yüksek Öncelik (EF / DSCP 46)
    elif ext in [".mp3", ".wav", ".aac", ".flac"]:
        return "AUDIO", 46, 10020
    # RESİM/DİĞER -> Düşük Öncelik (Best Effort / DSCP 0)
    else:
        return "IMAGE", 0, 80

# ===============================================================
#  GLOBAL MAC CACHE (TEK SEFER OKU)
# ===============================================================
SRC_MAC = None
DST_MAC = None

def init_mac_cache():
    """
    MAC'leri flood sırasında her paket için okumak ÇOK yavaş.
    Bu yüzden bir kere okuyup cache'liyoruz.
    """
    global SRC_MAC, DST_MAC

    try:
        SRC_MAC = get_iface_mac(VETH_IF)     # veth0 MAC
    except Exception as e:
        print(f"HATA: {VETH_IF} MAC okunamadı: {e}")
        print("-> Fallback: src MAC '00:00:00:00:00:01' kullanılacak")
        SRC_MAC = "00:00:00:00:00:01"

    # receiver 10.0.0.2 tarafında olduğuna göre hedef MAC veth1 olmalı
    try:
        DST_MAC = get_iface_mac("veth1")     # veth1 MAC
    except Exception as e:
        print(f"UYARI: veth1 MAC okunamadı: {e}")
        print("-> Fallback: dst MAC broadcast (ff:ff:ff:ff:ff:ff) kullanılacak")
        DST_MAC = "ff:ff:ff:ff:ff:ff"

    print(f"[MAC] SRC({VETH_IF})={SRC_MAC}  DST(veth1)={DST_MAC}")

# ===============================================================
#  SCAPY İLE HIZLI UDP TRAFİĞİ
# ===============================================================
def send_udp_traffic(payload_bytes, dscp, dport, count=1):
    """
    VETH üzerinden hızlı UDP flood.
    - DSCP: IP(tos=(dscp << 2))
    - dport: sınıfa göre (VOICE=10020, VIDEO=5003, BE=80)

    KRİTİK:
    - dst MAC doğru değilse receiver.py (kernel UDP socket) paketi görmez.
    """

    if SRC_MAC is None or DST_MAC is None:
        init_mac_cache()

    pkt = (
        Ether(src=SRC_MAC, dst=DST_MAC)
        / IP(src="10.0.0.1", dst="10.0.0.2", tos=(dscp << 2))
        / UDP(sport=5555, dport=dport)
        / Raw(payload_bytes)
    )

    for _ in range(count):
        sendp(pkt, iface=VETH_IF, verbose=False)
        time.sleep(0.0001)  # 0.1ms

# ===============================================================
#  IPC ÜZERİNDEN HEADER + BODY GÖNDERİCİ
# ===============================================================
def send_ipc_message(ftype, enc, data_bytes, name=""):
    header = f"TYPE={ftype};ENC={enc};LEN={len(data_bytes)}"
    if name:
        header += f";NAME={name}"
    header += "\n\n"

    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(SOCKET_PATH)
        s.sendall(header.encode() + data_bytes)
        s.close()
        return True, None
    except Exception as e:
        try:
            s.close()
        except OSError:
            pass
        return False, str(e)

# ===============================================================
#  WORKER: TEK BİR DOSYA İÇİN AĞIR FLOOD
# ===============================================================
def simulation_worker(filepath):
    filename = os.path.basename(filepath)
    ftype, dscp, dport = get_file_profile(filename)

    # --- BURST AYARLARI (AŞIRI YÜK) ---
    if ftype == "VIDEO":
        burst_size = 120
    elif ftype == "AUDIO":
        burst_size = 280
    else:
        burst_size = 100  # IMAGE / BE

    print(
        f"--> [AUTO] SALDIRI BAŞLIYOR: {filename} "
        f"(Tip:{ftype}, DSCP={dscp}, DPORT={dport}, Pkt={burst_size})"
    )

    try:
        with open(filepath, "rb") as f:
            raw_data = f.read()
        data_b64 = base64.b64encode(raw_data)

        ok, err = send_ipc_message(ftype, "b64", data_b64, filename)
        if not ok:
            print(f"HATA (IPC): {err}")
            return

        payload = f"STREAM-{filename}".encode()
        send_udp_traffic(payload, dscp, dport, count=burst_size)
        print(f"--> [AUTO] Bitti: {filename}")

    except Exception as e:
        print(f"Dosya Hatası ({filename}): {e}")

# ===============================================================
#  ANA PROGRAM
# ===============================================================
def main():
    if os.geteuid() != 0:
        print("UYARI: Scapy için 'sudo' gereklidir.")
        sys.exit(1)

    if not os.path.exists(TARGET_DIR):
        os.makedirs(TARGET_DIR)

    # MAC'leri baştan cache'le (hem log görürsün hem de flood hızlanır)
    init_mac_cache()

    print("=== QoS-LAB ULTIMATE CLIENT (AGRESSIVE MODE) ===")
    print("Modlar:")
    print("  1. Manuel: 'voice', 'video', 'be', 'packet:mesaj'")
    print(f"  2. Oto Sim: 'sim' (Klasör: {TARGET_DIR} içindekileri FLOOD yapar)")
    print("-----------------------------------------------------------")

    while True:
        try:
            cmd = input("Komut> ").strip()
        except EOFError:
            break

        if not cmd:
            continue
        if cmd == "exit":
            break

        if cmd == "sim":
            files = glob.glob(os.path.join(TARGET_DIR, "*"))
            if not files:
                print(f"UYARI: '{TARGET_DIR}' klasörü boş!")
                continue

            print(f">>> {len(files)} dosya için YÜK TESTİ başlatılıyor...")
            threads = []
            for f in files:
                if os.path.isfile(f):
                    t = threading.Thread(target=simulation_worker, args=(f,))
                    t.start()
                    threads.append(t)

            for t in threads:
                t.join()

            ok, err = send_ipc_message("FLUSH", "none", b"")
            print(">>> FLUSH sent." if ok else f">>> FLUSH failed: {err}")
            print(">>> Yük Testi Tamamlandı.\n")
            continue

        if cmd == "voice":
            print("[MANUAL] Voice Flood (50000 pkt)...")
            send_udp_traffic(b"MANUAL-VOICE", 46, 10020, count=50000)
            continue

        if cmd == "video":
            print("[MANUAL] Video Flood (50000 pkt)...")
            send_udp_traffic(b"MANUAL-VIDEO", 34, 5003, count=50000)
            continue

        if cmd == "be":
            print("[MANUAL] Best Effort Flood (50000 pkt)...")
            send_udp_traffic(b"MANUAL-BE", 0, 80, count=50000)
            continue

        if cmd == "mix":
            print("[MANUAL] MIX Flood (VOICE+VIDEO+BE, her biri 30000 pkt)...")
            threads = [
                threading.Thread(target=send_udp_traffic, args=(b"MIX-VOICE", 46, 10020, 30000)),
                threading.Thread(target=send_udp_traffic, args=(b"MIX-VIDEO", 34, 5003, 30000)),
                threading.Thread(target=send_udp_traffic, args=(b"MIX-BE", 0, 80, 30000)),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            print("[MANUAL] MIX Flood bitti.\n")
            continue

        if cmd.startswith("packet:"):
            payload = cmd[7:].encode()
            ok, err = send_ipc_message("PACKET", "none", payload)
            if ok:
                send_udp_traffic(payload, 0, 80, count=1000)
                print(f"[SENT] Best Effort Flood: {payload}")
            else:
                print(f"HATA (IPC): {err}")
            continue

        print("Bilinmeyen komut. Kullan: voice, video, be, mix, sim, packet:<msg>, exit")

if __name__ == "__main__":
    main()

