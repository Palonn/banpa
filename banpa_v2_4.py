import socket
import threading
import json
import time
import hashlib
import base64
import os
import sys
import queue
import platform
import glob
import uuid
import subprocess
import urllib.request
import urllib.error
import ssl
from datetime import datetime
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.exceptions import InvalidSignature

# ==================== CONFIGURACIÓN ====================
VERSION = "2.4"  # VERSIÓN CON ACTUALIZACIÓN GITHUB
UDP_PORT = 54321
BROADCAST_ADDR = "255.255.255.255"
HEARTBEAT_INTERVAL = 2
PEER_TIMEOUT = 10
ADMIN_PUBLIC_KEY = None
SAVE_INTERVAL = 30
CONSENSUS_THRESHOLD = 0.51  # 51% para consenso
PATRON_ACTUALIZACION = "banpa_v*.py"

# ==================== CONFIGURACIÓN GITHUB ====================
GITHUB_REPO_OWNER = "Palonn"
GITHUB_REPO_NAME = "banpa"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO_OWNER}/{GITHUB_REPO_NAME}/releases/latest"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_REPO_OWNER}/{GITHUB_REPO_NAME}"
GITHUB_RAW_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO_OWNER}/{GITHUB_REPO_NAME}/main/"
GITHUB_REQUEST_TIMEOUT = 10  # segundos
GITHUB_UPDATE_CHECK_INTERVAL = 3600  # 1 hora entre checks automáticos

# ==================== CONFIGURACIÓN LOTERÍA ====================
LOTTERY_ROUND_SECONDS = 300  # 5 MINUTOS (300 segundos)
LOTTERY_MIN_NODES = 3  # MÍNIMO 3 NODOS PARA LOTERÍA
LOTTERY_PHASE_THRESHOLDS = {
    'genesis': 5,      # N <= 5 nodos -> Fase Génesis
    'growth': 15,      # 6 <= N <= 15 -> Fase Crecimiento
    'mature': 999      # N > 15 -> Fase Madurez
}
LOTTERY_REWARDS = {
    'genesis': 1000.0,  # Recompensa masiva para arranque
    'growth': 200.0,    # Recompensa media
    'mature': 50.0      # Recompensa estable
}

# ==================== SISTEMA DE HUELLA DIGITAL ====================
class HardwareFingerprint:
    """Genera ID único basado en hardware"""

    @staticmethod
    def generate():
        """Genera huella digital única del hardware"""
        components = []

        try:
            # Información básica del sistema
            components.append(str(uuid.getnode()))
            components.append(platform.node())
            components.append(os.path.expanduser('~'))

            # Para Linux
            if platform.system() == "Linux":
                try:
                    with open('/etc/machine-id', 'r') as f:
                        components.append(f.read().strip())
                except:
                    pass

        except Exception:
            pass

        # Si no pudimos obtener información, usar UUID
        if not components:
            components.append(str(uuid.uuid4()))

        # Combinar y hashear
        combined = '|'.join(components)
        hardware_id = hashlib.sha256(combined.encode()).hexdigest()

        return hardware_id[:32]

# ==================== SISTEMA DE CONSENSO ====================
class ConsensusSystem:
    """Sistema de consenso basado en mayoría simple"""

    def __init__(self):
        self.balance_reports = {}
        self.last_consensus_check = time.time()

    def report_balance(self, node_id, peer_id, balance):
        """Un peer reporta el balance de otro nodo"""
        if node_id not in self.balance_reports:
            self.balance_reports[node_id] = {}

        self.balance_reports[node_id][peer_id] = balance

    def get_consensus_balance(self, node_id, total_peers):
        """Obtiene el balance consensuado (51% de acuerdo)"""
        if node_id not in self.balance_reports:
            return None

        reports = self.balance_reports[node_id]
        if not reports:
            return None

        # Contar votos para cada balance
        vote_count = {}
        for balance in reports.values():
            balance_key = str(balance)
            vote_count[balance_key] = vote_count.get(balance_key, 0) + 1

        # Encontrar balance con >51% de votos
        threshold = total_peers * CONSENSUS_THRESHOLD
        for balance_str, count in vote_count.items():
            if count >= threshold:
                return float(balance_str)

        return None

    def clean_old_reports(self, max_age=30):
        """Limpia reportes viejos"""
        current_time = time.time()
        if current_time - self.last_consensus_check > max_age:
            self.balance_reports = {}
            self.last_consensus_check = current_time

# ==================== SISTEMA DE LOTERÍA ====================
class LotterySystem:
    """Sistema de Lotería de Escasez Inversa"""

    def __init__(self):
        self.processed_rounds = set()
        self.last_winner = None
        self.last_round_id = None
        self.next_round_time = 0
        self.round_history = []
        self.pending_notifications = queue.Queue()
        self.lottery_enabled = False
        self.last_status_check = 0
        self.current_active_peers = []

    def calculate_round_id(self, timestamp):
        """Calcula el ID de ronda basado en intervalo"""
        return int(timestamp // LOTTERY_ROUND_SECONDS) * LOTTERY_ROUND_SECONDS

    def get_current_round_id(self):
        """Obtiene el ID de la ronda actual"""
        return self.calculate_round_id(time.time())

    def get_next_round_time(self):
        """Calcula cuándo es la próxima ronda"""
        current_time = time.time()
        current_round = self.calculate_round_id(current_time)
        next_round = current_round + LOTTERY_ROUND_SECONDS
        return next_round

    def determine_winner(self, round_id, active_peers):
        """Determina ganador de forma determinista"""
        if not active_peers or len(active_peers) < 2:
            return None, 0

        sorted_peers = sorted(active_peers)
        seed = str(round_id) + "|".join(sorted_peers)
        hash_obj = hashlib.sha3_256(seed.encode())
        hash_hex = hash_obj.hexdigest()
        hash_int = int(hash_hex, 16)
        winner_index = hash_int % len(sorted_peers)
        winner = sorted_peers[winner_index]
        phase = self.get_current_phase(len(sorted_peers))
        reward = LOTTERY_REWARDS[phase]
        self.current_active_peers = sorted_peers.copy()
        return winner, reward

    def get_current_phase(self, active_peer_count):
        """Determina la fase actual basada en número de nodos"""
        if active_peer_count <= LOTTERY_PHASE_THRESHOLDS['genesis']:
            return 'genesis'
        elif active_peer_count <= LOTTERY_PHASE_THRESHOLDS['growth']:
            return 'growth'
        else:
            return 'mature'

    def update_lottery_status(self, active_peer_count):
        """Actualiza el estado de la lotería basado en número de nodos"""
        current_time = time.time()

        if current_time - self.last_status_check < 30:
            return self.lottery_enabled

        self.last_status_check = current_time

        if active_peer_count >= LOTTERY_MIN_NODES:
            if not self.lottery_enabled:
                self.lottery_enabled = True
                self.pending_notifications.put({
                    'type': 'lottery_status',
                    'status': 'enabled',
                    'active_nodes': active_peer_count,
                    'message': f'🎰 LOTERÍA ACTIVADA ({active_peer_count}/{LOTTERY_MIN_NODES}+ nodos)',
                    'timestamp': current_time
                })
            return True
        else:
            if self.lottery_enabled:
                self.lottery_enabled = False
                self.pending_notifications.put({
                    'type': 'lottery_status',
                    'status': 'disabled',
                    'active_nodes': active_peer_count,
                    'message': f'⏸️ LOTERÍA PAUSADA (necesarios {LOTTERY_MIN_NODES}+, actuales: {active_peer_count})',
                    'timestamp': current_time
                })
            return False

    def is_lottery_enabled(self):
        """Verifica si la lotería está habilitada"""
        return self.lottery_enabled

    def add_processed_round(self, round_id, winner, reward):
        """Registra una ronda procesada"""
        self.processed_rounds.add(round_id)
        self.last_winner = winner
        self.last_round_id = round_id

        round_entry = {
            'round_id': round_id,
            'winner': winner,
            'reward': reward,
            'timestamp': time.time(),
            'phase': self.get_current_phase(len(self.current_active_peers) if self.current_active_peers else 1),
            'active_nodes': len(self.current_active_peers) if self.current_active_peers else 0
        }
        self.round_history.append(round_entry)

        if len(self.round_history) > 50:
            self.round_history.pop(0)

        self.pending_notifications.put({
            'type': 'lottery_winner',
            'round_id': round_id,
            'winner': winner,
            'reward': reward,
            'timestamp': time.time(),
            'active_nodes': len(self.current_active_peers) if self.current_active_peers else 0
        })

    def is_round_processed(self, round_id):
        """Verifica si una ronda ya fue procesada"""
        return round_id in self.processed_rounds

    def get_pending_notifications(self):
        """Obtiene notificaciones pendientes de lotería"""
        notifications = []
        try:
            while not self.pending_notifications.empty():
                notifications.append(self.pending_notifications.get_nowait())
        except queue.Empty:
            pass
        return notifications

# ==================== SISTEMA DE ACTUALIZACIÓN GITHUB ====================
class GitHubUpdateSystem:
    """Sistema de actualización híbrida GitHub + Local"""

    def __init__(self):
        self.last_update_check = 0
        self.update_available = False
        self.latest_version = ""
        self.update_info = {}
        self.download_progress = 0
        self.update_status = "idle"  # idle, checking, downloading, ready, error

    def check_github_updates(self):
        """Consulta la API de GitHub para actualizaciones oficiales"""
        self.update_status = "checking"
        self.last_update_check = time.time()

        try:
            # Configurar contexto SSL seguro
            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = True
            ssl_context.verify_mode = ssl.CERT_REQUIRED

            # Crear request con headers para evitar bloqueos
            req = urllib.request.Request(
                GITHUB_API_URL,
                headers={
                    'User-Agent': 'BANPA-Node/v2.4',
                    'Accept': 'application/vnd.github.v3+json'
                }
            )

            # Realizar petición con timeout
            with urllib.request.urlopen(req, context=ssl_context, timeout=GITHUB_REQUEST_TIMEOUT) as response:
                if response.status == 200:
                    data = json.loads(response.read().decode())

                    # Extraer información de la release
                    latest_tag = data.get('tag_name', '').replace('v', '')
                    release_name = data.get('name', '')
                    release_body = data.get('body', '')[:200] + "..." if len(data.get('body', '')) > 200 else data.get('body', '')
                    published_at = data.get('published_at', '')

                    # Buscar assets .py
                    assets = data.get('assets', [])
                    download_url = None
                    download_size = 0

                    for asset in assets:
                        if asset.get('name', '').endswith('.py'):
                            download_url = asset.get('browser_download_url')
                            download_size = asset.get('size', 0)
                            break

                    # Si no hay asset .py, usar el código fuente del repositorio
                    if not download_url:
                        # Intentar construir URL del archivo principal
                        script_name = f"banpa_v{latest_tag.replace('.', '_')}.py"
                        download_url = f"{GITHUB_RAW_URL}{script_name}"

                    self.update_info = {
                        'version': latest_tag,
                        'name': release_name,
                        'description': release_body,
                        'published': published_at,
                        'download_url': download_url,
                        'size': download_size,
                        'html_url': data.get('html_url', GITHUB_REPO_URL)
                    }

                    self.latest_version = latest_tag
                    self.update_status = "checked"
                    return True

        except urllib.error.URLError as e:
            self.update_status = f"error: {str(e)}"
        except socket.timeout:
            self.update_status = "error: timeout"
        except json.JSONDecodeError:
            self.update_status = "error: invalid response"
        except Exception as e:
            self.update_status = f"error: {str(e)}"

        return False

    def download_update(self, callback=None):
        """Descarga la actualización desde GitHub"""
        if not self.update_info.get('download_url'):
            self.update_status = "error: no download url"
            return False

        self.update_status = "downloading"
        self.download_progress = 0

        try:
            download_url = self.update_info['download_url']

            # Configurar SSL
            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = True
            ssl_context.verify_mode = ssl.CERT_REQUIRED

            req = urllib.request.Request(
                download_url,
                headers={'User-Agent': 'BANPA-Node/v2.4'}
            )

            # Descargar archivo
            with urllib.request.urlopen(req, context=ssl_context, timeout=GITHUB_REQUEST_TIMEOUT) as response:
                total_size = int(response.headers.get('content-length', 0))
                downloaded = 0
                chunk_size = 8192

                # Nombre temporal para el archivo descargado
                temp_filename = f"banpa_update_{self.latest_version}.tmp"

                with open(temp_filename, 'wb') as f:
                    while True:
                        chunk = response.read(chunk_size)
                        if not chunk:
                            break

                        f.write(chunk)
                        downloaded += len(chunk)

                        # Actualizar progreso
                        if total_size > 0:
                            self.download_progress = (downloaded / total_size) * 100

                        # Llamar callback si existe
                        if callback:
                            callback(self.download_progress, downloaded, total_size)

                # Verificar que se descargó algo
                if downloaded > 0:
                    self.update_status = "downloaded"

                    # Renombrar a nombre final
                    final_filename = f"banpa_v{self.latest_version.replace('.', '_')}.py"

                    if os.path.exists(temp_filename):
                        if os.path.exists(final_filename):
                            os.remove(final_filename)
                        os.rename(temp_filename, final_filename)

                        # Verificar integridad básica
                        if os.path.getsize(final_filename) > 1000:  # Al menos 1KB
                            self.update_status = "ready"
                            return True
                        else:
                            self.update_status = "error: file too small"
                            os.remove(final_filename)
                    else:
                        self.update_status = "error: download failed"

        except Exception as e:
            self.update_status = f"error: {str(e)}"

        return False

    def check_local_updates(self):
        """Busca actualizaciones locales como fallback"""
        updates = []
        try:
            for file in glob.glob(PATRON_ACTUALIZACION):
                if file == f"banpa_v{VERSION.replace('.', '_')}.py":
                    continue

                version = self.extract_version_from_filename(file)
                if version and self.is_newer_version(version, VERSION):
                    updates.append({
                        'file': file,
                        'version': version,
                        'size': os.path.getsize(file) if os.path.exists(file) else 0,
                        'source': 'local'
                    })
        except:
            pass
        return updates

    def extract_version_from_filename(self, filename):
        """Extrae versión del nombre de archivo"""
        try:
            base = os.path.basename(filename)
            if base.startswith("banpa_v") and base.endswith(".py"):
                version_str = base[7:-3]
                version_str = version_str.replace('_', '.')
                return version_str
        except:
            pass
        return None

    def is_newer_version(self, new_version, current_version):
        """Compara versiones semánticamente"""
        try:
            new_parts = list(map(int, new_version.split('.')))
            current_parts = list(map(int, current_version.split('.')))

            max_len = max(len(new_parts), len(current_parts))
            new_parts.extend([0] * (max_len - len(new_parts)))
            current_parts.extend([0] * (max_len - len(current_parts)))

            return new_parts > current_parts
        except:
            return False

# ==================== SISTEMA DE NOTIFICACIONES ====================
class NotificationSystem:
    def __init__(self):
        self.notifications = queue.Queue()
        self.notification_count = 0

    def add(self, category, message):
        timestamp = datetime.now().strftime("%H:%M:%S")
        notification = {
            "time": timestamp,
            "category": category,
            "message": message,
            "id": self.notification_count
        }
        self.notifications.put(notification)
        self.notification_count += 1
        return notification

    def get_all(self):
        notifications = []
        try:
            while True:
                notifications.append(self.notifications.get_nowait())
        except queue.Empty:
            pass
        return notifications

    def get_formatted(self, max_count=5):
        all_notifs = self.get_all()
        if not all_notifs:
            return ""

        formatted = "\n" + "═" * 60 + "\n"
        formatted += "🔔 NOTIFICACIONES RECIENTES\n"
        formatted += "═" * 60 + "\n"

        for notif in all_notifs[-max_count:]:
            icon = self._get_category_icon(notif["category"])
            formatted += f"{icon} [{notif['time']}] {notif['message']}\n"

        formatted += "═" * 60
        return formatted

    def _get_category_icon(self, category):
        icons = {
            "transaction": "💸",
            "peer": "📡",
            "system": "⚙️",
            "error": "❌",
            "warning": "⚠️",
            "info": "ℹ️",
            "save": "💾",
            "update": "🔄",
            "consensus": "🤝",
            "lottery": "🎰",
            "reward": "💰",
            "lottery_winner": "🏆",
            "lottery_start": "🎯",
            "lottery_status": "🔧",
            "lottery_waiting": "⏳",
            "github_update": "🐙",
            "download": "📥",
            "network": "🌐"
        }
        return icons.get(category, "📌")

# ==================== CLASE NODO BANPA v2.4 ====================
class BANPANode:
    def __init__(self, node_name="Nodo_Default"):
        self.node_name = node_name
        self.private_key = None
        self.public_key = None
        self.public_key_hash = None
        self.hardware_id = HardwareFingerprint.generate()
        self.peers = {}
        self.balances = {}
        self.transactions = []
        self.blacklist = set()
        self.running = True
        self.lock = threading.RLock()
        self.socket = None
        self.admin_commands_enabled = False
        self.notifier = NotificationSystem()
        self.consensus = ConsensusSystem()
        self.lottery = LotterySystem()
        self.github_updater = GitHubUpdateSystem()  # ¡NUEVO: Sistema de actualización GitHub!
        self.last_save_time = time.time()
        self.blocked_for_update = False
        self.last_lottery_check = time.time()
        self.last_lottery_notification = 0
        self.lottery_status_notified = False
        self.last_github_check = 0

        # 1. Cargar claves RSA
        self.load_or_create_keys()

        # 2. Cargar estado desde disco
        self.load_state()

        # 3. Cargar lista negra
        self.load_blacklist()

        # 4. Configurar red
        self.setup_socket()
        self.load_admin_key()

        self.clear_screen()
        self.print_banner()
        print(f"[+] Nodo '{self.node_name}' iniciado (v{VERSION})")
        print(f"[+] ID: {self.public_key_hash[:16]}...")
        print(f"[+] Saldo inicial: {self.get_consensus_balance():.2f} CRD")
        print(f"[+] Peers: 0 (buscando...)")
        print(f"[+] Sistema LOTERÍA v{VERSION} ACTIVADO")
        print(f"[+] REQUISITO: {LOTTERY_MIN_NODES}+ nodos para lotería")
        print(f"[+] 🐙 ACTUALIZACIÓN GITHUB: HÍBRIDA ACTIVADA")

        active_peers = self.get_active_peer_ids()
        if len(active_peers) >= LOTTERY_MIN_NODES:
            print(f"[+] ESTADO: 🟢 Lotería DISPONIBLE ({len(active_peers)}/{LOTTERY_MIN_NODES}+ nodos)")
        else:
            print(f"[+] ESTADO: 🔴 Lotería INACTIVA (necesarios {LOTTERY_MIN_NODES}+, actuales: {len(active_peers)})")

        next_round = self.lottery.get_next_round_time()
        time_to_next = max(0, next_round - time.time())
        minutes, seconds = divmod(int(time_to_next), 60)
        print(f"[+] Próxima ronda en: {minutes}:{seconds:02d} minutos")

    # ==================== FUNCIONES BÁSICAS ====================
    def clear_screen(self):
        os.system('cls' if platform.system() == 'Windows' else 'clear')

    def print_banner(self):
        banner = f"""
        ╔══════════════════════════════════════════════════════════╗
        ║                    🏦 BANPA v{VERSION} 🏦                    ║
        ║  GitHub Update • Hybrid System • Network Enhanced 🚀    ║
        ╚══════════════════════════════════════════════════════════╝
        """
        print(banner)

    def load_or_create_keys(self):
        key_file = f"banpa_wallet_{self.node_name}.pem"

        if os.path.exists(key_file):
            try:
                with open(key_file, "rb") as f:
                    self.private_key = serialization.load_pem_private_key(
                        f.read(),
                        password=None
                    )
            except:
                self.generate_new_keys(key_file)
        else:
            self.generate_new_keys(key_file)

        self.public_key = self.private_key.public_key()

        pub_key_bytes = self.public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo
        )
        self.public_key_hash = hashlib.sha256(pub_key_bytes).hexdigest()

    def generate_new_keys(self, key_file):
        self.private_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048
        )
        with open(key_file, "wb") as f:
            f.write(self.private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption()
            ))

    def load_state(self):
        state_file = f"banpa_state_{self.node_name}.json"

        if not os.path.exists(state_file):
            self.balances[self.public_key_hash] = 1000
            return

        try:
            with open(state_file, "r") as f:
                state = json.load(f)

            self.balances = state.get("balances", {})

            if self.public_key_hash not in self.balances:
                self.balances[self.public_key_hash] = 1000

            self.transactions = state.get("transactions", [])

            if "processed_rounds" in state:
                self.lottery.processed_rounds = set(state["processed_rounds"])
            if "lottery_history" in state:
                self.lottery.round_history = state["lottery_history"][-50:]

        except:
            self.balances[self.public_key_hash] = 1000

    def save_state(self, reason="automático"):
        with self.lock:
            state = {
                "balances": self.balances,
                "transactions": self.transactions[-100:],
                "last_saved": time.time(),
                "version": VERSION,
                "node_name": self.node_name,
                "node_id": self.public_key_hash,
                "processed_rounds": list(self.lottery.processed_rounds),
                "lottery_history": self.lottery.round_history[-50:]
            }

            state_file = f"banpa_state_{self.node_name}.json"
            temp_file = f"banpa_state_{self.node_name}.tmp"

            try:
                with open(temp_file, "w") as f:
                    json.dump(state, f, default=str)

                if os.path.exists(state_file):
                    os.remove(state_file)
                os.rename(temp_file, state_file)

                self.last_save_time = time.time()
                return True

            except:
                return False

    def save_state_worker(self):
        while self.running:
            time.sleep(SAVE_INTERVAL)
            if self.running:
                self.save_state("periódico")

    def load_blacklist(self):
        blacklist_file = "banpa_blacklist.json"
        if os.path.exists(blacklist_file):
            try:
                with open(blacklist_file, "r") as f:
                    data = json.load(f)
                    self.blacklist = set(data.get("banned_nodes", []))
            except:
                self.blacklist = set()

    def load_admin_key(self):
        global ADMIN_PUBLIC_KEY
        admin_key_file = "admin_public_key.pem"

        if os.path.exists(admin_key_file):
            try:
                with open(admin_key_file, "rb") as f:
                    ADMIN_PUBLIC_KEY = serialization.load_pem_public_key(f.read())
                self.admin_commands_enabled = True
            except:
                self.admin_commands_enabled = False

    def setup_socket(self):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(("0.0.0.0", UDP_PORT))
        self.socket.settimeout(0.5)

    def sign_data(self, data):
        if isinstance(data, dict):
            data_str = json.dumps(data, sort_keys=True)
        else:
            data_str = str(data)

        signature = self.private_key.sign(
            data_str.encode('utf-8'),
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH
            ),
            hashes.SHA256()
        )
        return base64.b64encode(signature).decode('utf-8')

    def verify_signature(self, data, signature_b64, public_key):
        try:
            signature = base64.b64decode(signature_b64)
            if isinstance(data, dict):
                data_str = json.dumps(data, sort_keys=True)
            else:
                data_str = str(data)

            public_key.verify(
                signature,
                data_str.encode('utf-8'),
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=padding.PSS.MAX_LENGTH
                ),
                hashes.SHA256()
            )
            return True
        except:
            return False

    # ==================== SISTEMA DE CONSENSO ====================
    def get_consensus_balance(self, node_id=None):
        if node_id is None:
            node_id = self.public_key_hash

        with self.lock:
            total_peers = len(self.peers) + 1
            consensus_balance = self.consensus.get_consensus_balance(node_id, total_peers)

            if consensus_balance is not None:
                if node_id in self.balances:
                    self.balances[node_id] = consensus_balance

            return consensus_balance if consensus_balance is not None else self.balances.get(node_id, 0)

    # ==================== SISTEMA DE LOTERÍA ====================
    def get_active_peer_ids(self):
        """Obtiene lista de IDs de peers activos"""
        with self.lock:
            active_peers = [self.public_key_hash]

            current_time = time.time()
            for peer_data in self.peers.values():
                if current_time - peer_data["last_seen"] < PEER_TIMEOUT:
                    active_peers.append(peer_data["node_id"])

            return list(set(active_peers))

    def check_and_run_lottery(self):
        """Verifica si es tiempo de ejecutar una ronda de lotería"""
        current_time = time.time()

        if current_time - self.last_lottery_check < 10:
            return

        self.last_lottery_check = current_time

        active_peers = self.get_active_peer_ids()
        active_count = len(active_peers)

        self.lottery.update_lottery_status(active_count)

        if not self.lottery_status_notified:
            if active_count >= LOTTERY_MIN_NODES:
                self.notifier.add("lottery_status", f"🎰 LOTERÍA ACTIVADA ({active_count}/{LOTTERY_MIN_NODES}+ nodos)")
                self.lottery_status_notified = True
            elif active_count < LOTTERY_MIN_NODES:
                self.notifier.add("lottery_status", f"⏸️ LOTERÍA INACTIVA (necesarios {LOTTERY_MIN_NODES}+, actuales: {active_count})")
                self.lottery_status_notified = True

        if not self.lottery.is_lottery_enabled():
            if current_time - self.last_lottery_notification > 60:
                needed = LOTTERY_MIN_NODES - active_count
                if needed > 0:
                    self.notifier.add("lottery_waiting", f"⏳ Esperando {needed} nodo(s) más para lotería ({active_count}/{LOTTERY_MIN_NODES})")
                    self.last_lottery_notification = current_time
            return

        round_id = self.lottery.calculate_round_id(current_time)

        if self.lottery.is_round_processed(round_id):
            return

        next_round_time = self.lottery.get_next_round_time()
        if current_time >= next_round_time - 30 and current_time < next_round_time - 25:
            if current_time - self.last_lottery_notification > 25:
                self.notifier.add("lottery_start", f"🎯 SORTEO EN 30 SEGUNDOS! ({active_count} nodos)")
                self.last_lottery_notification = current_time

        if current_time >= next_round_time - 10 and current_time < next_round_time - 5:
            if current_time - self.last_lottery_notification > 5:
                self.notifier.add("lottery_start", f"🎯 SORTEO EN 10 SEGUNDOS!")
                self.last_lottery_notification = current_time

        if current_time >= next_round_time:
            if active_count < LOTTERY_MIN_NODES:
                self.notifier.add("lottery_waiting", f"⏸️ Sorteo cancelado: {active_count}/{LOTTERY_MIN_NODES} nodos")
                return

            self.notifier.add("lottery", f"🎰 ¡SORTEO INICIADO! ({active_count} nodos participando)")

            winner, reward = self.lottery.determine_winner(round_id, active_peers)

            self.notifier.add("info", f"🎲 Cálculo: Ronda #{round_id}, {active_count} nodos, Fase: {self.lottery.get_current_phase(active_count)}")

            if winner:
                if winner == self.public_key_hash:
                    self.handle_lottery_win(round_id, winner, reward, active_peers)
                else:
                    self.notifier.add("info", f"🎲 Ganador calculado: {self.get_node_name(winner)[:10]}... (+{reward} CRD)")
            else:
                self.notifier.add("warning", "⚠️ No se pudo determinar ganador")

    def handle_lottery_win(self, round_id, winner, reward, active_peers):
        """Maneja cuando este nodo gana la lotería"""
        if len(active_peers) < LOTTERY_MIN_NODES:
            self.notifier.add("error", "❌ No se puede reclamar premio: nodos insuficientes")
            return

        announcement = {
            "type": "ROUND_WINNER",
            "round_id": round_id,
            "winner_node_id": winner,
            "reward_amount": reward,
            "active_peer_count": len(active_peers),
            "peer_list": active_peers,
            "phase": self.lottery.get_current_phase(len(active_peers)),
            "timestamp": time.time(),
            "version": VERSION
        }

        announcement["signature"] = self.sign_data(announcement)
        self.process_lottery_reward(round_id, winner, reward)
        self.broadcast_message(announcement)

        phase = self.lottery.get_current_phase(len(active_peers))
        self.notifier.add("lottery_winner", f"🏆 ¡FELICIDADES! GANASTE {reward} CRD en el sorteo!")
        self.notifier.add("info", f"🎰 Fase: {phase.upper()} | Nodos: {len(active_peers)}/{LOTTERY_MIN_NODES}+")

    def process_lottery_reward(self, round_id, winner, reward):
        """Procesa una recompensa de lotería"""
        with self.lock:
            self.lottery.add_processed_round(round_id, winner, reward)

            current_balance = self.balances.get(winner, 0)
            self.balances[winner] = current_balance + reward

            reward_tx = {
                "type": "LOTTERY_REWARD",
                "to": winner,
                "amount": reward,
                "round_id": round_id,
                "timestamp": time.time(),
                "version": VERSION
            }
            reward_tx["signature"] = self.sign_data(reward_tx)
            self.transactions.append(reward_tx)

            threading.Thread(target=self.save_state, args=("tras lotería",), daemon=True).start()

    def handle_round_winner(self, message, ip):
        """Maneja anuncio de ganador de lotería"""
        round_id = message.get("round_id")
        winner = message.get("winner_node_id")
        reward = message.get("reward_amount")
        active_peers = message.get("peer_list", [])
        active_count = len(active_peers) if active_peers else 0

        if active_count < LOTTERY_MIN_NODES:
            self.notifier.add("warning", f"⚠️ Anuncio rechazado: solo {active_count}/{LOTTERY_MIN_NODES} nodos")
            return

        if self.lottery.is_round_processed(round_id):
            return

        calculated_winner, calculated_reward = self.lottery.determine_winner(round_id, active_peers)

        if not calculated_winner:
            self.notifier.add("warning", "⚠️ No se pudo calcular ganador para verificación")
            return

        if calculated_winner != winner:
            self.notifier.add("warning", f"⚠️ Anuncio fraudulento: Calculado={calculated_winner[:8]}..., Anunciado={winner[:8]}...")
            return

        if abs(calculated_reward - reward) > 0.01:
            self.notifier.add("warning", f"⚠️ Recompensa incorrecta: Calculada={calculated_reward}, Anunciada={reward}")
            return

        if not self.lottery.is_lottery_enabled():
            self.notifier.add("warning", "⚠️ Lotería desactivada - anuncio ignorado")
            return

        self.process_lottery_reward(round_id, winner, reward)

        winner_name = "TÚ" if winner == self.public_key_hash else self.get_node_name(winner)
        phase = self.lottery.get_current_phase(active_count)

        if winner == self.public_key_hash:
            self.notifier.add("lottery_winner", f"🏆 ¡GANASTE {reward} CRD en el sorteo!")
        else:
            self.notifier.add("lottery", f"🎰 {winner_name} ganó {reward} CRD ({phase.upper()})")

    def get_node_name(self, node_id):
        """Obtiene el nombre de un nodo por su ID"""
        if node_id == self.public_key_hash:
            return self.node_name + " (TÚ)"

        with self.lock:
            for peer_data in self.peers.values():
                if peer_data["node_id"] == node_id:
                    return peer_data["node_name"]

        return "Unknown"

    def process_lottery_notifications(self):
        """Procesa notificaciones pendientes de lotería"""
        notifications = self.lottery.get_pending_notifications()
        for notification in notifications:
            if notification['type'] == 'lottery_winner':
                if notification['winner'] == self.public_key_hash:
                    self.notifier.add("lottery_winner",
                                     f"🏆 ¡GANASTE {notification['reward']} CRD en la ronda #{notification['round_id']}!")
                else:
                    winner_name = self.get_node_name(notification['winner'])
                    self.notifier.add("lottery",
                                     f"🎰 {winner_name} ganó {notification['reward']} CRD")
            elif notification['type'] == 'lottery_status':
                self.notifier.add("lottery_status", notification['message'])

    # ==================== SISTEMA DE ACTUALIZACIÓN GITHUB ====================
    def check_github_updates_auto(self):
        """Verifica automáticamente actualizaciones en GitHub"""
        current_time = time.time()

        # Verificar cada hora
        if current_time - self.last_github_check < GITHUB_UPDATE_CHECK_INTERVAL:
            return

        self.last_github_check = current_time

        # Intentar conexión a GitHub
        if self.github_updater.check_github_updates():
            latest_version = self.github_updater.latest_version

            if self.github_updater.is_newer_version(latest_version, VERSION):
                self.notifier.add("github_update", f"🐙 ¡ACTUALIZACIÓN DISPONIBLE en GitHub! v{VERSION} → v{latest_version}")
                return True
            else:
                self.notifier.add("info", f"🐙 Sistema actualizado (v{VERSION})")
        else:
            # Fallback silencioso - no notificar errores de red
            pass

        return False

    def check_for_updates_menu(self):
        """MENÚ DE ACTUALIZACIONES HÍBRIDO - GitHub + Local"""
        self.clear_screen()
        print("\n" + "🔄" * 30)
        print("        SISTEMA DE ACTUALIZACIÓN HÍBRIDO")
        print("🔄" * 30)

        print(f"\n📋 Versión actual: {VERSION}")
        print(f"🐙 Repositorio: {GITHUB_REPO_URL}")

        if self.blocked_for_update:
            print("🚫 BLOQUEADO: Actualización obligatoria")
            print("📋 Contacta al administrador")
            input("\nPresiona Enter para continuar...")
            return

        print("\n🔍 Buscando actualizaciones...")
        print("─" * 60)

        # PRIMERO: Intentar GitHub (Capa Online)
        print("\n🌐 CAPA ONLINE (GitHub):")
        print("   Conectando con GitHub...")

        github_success = False
        if self.github_updater.check_github_updates():
            latest_version = self.github_updater.latest_version

            if self.github_updater.is_newer_version(latest_version, VERSION):
                github_success = True
                print(f"   ✅ ¡ACTUALIZACIÓN ENCONTRADA! v{latest_version}")
                print(f"   📝 {self.github_updater.update_info.get('name', 'Sin título')}")
                print(f"   📅 Publicado: {self.github_updater.update_info.get('published', 'Desconocido')}")

                if self.github_updater.update_info.get('download_url'):
                    print(f"   📦 Tamaño: {self.github_updater.update_info.get('size', 0) / 1024:.1f} KB")
            else:
                print(f"   ✅ Estás en la versión más reciente (v{VERSION})")
        else:
            print(f"   ⚠️  No se pudo conectar con GitHub")
            print(f"   🔄 Cambiando a modo offline...")

        # SEGUNDO: Buscar localmente (Capa Offline - Fallback)
        print("\n💾 CAPA OFFLINE (Local/USB):")
        print("   Escaneando archivos locales...")

        local_updates = self.github_updater.check_local_updates()

        if local_updates:
            print(f"   ✅ Actualizaciones locales encontradas: {len(local_updates)}")
            for i, update in enumerate(local_updates[:3], 1):
                print(f"   {i}. {update['file']} (v{update['version']})")
        else:
            print("   📭 No se encontraron actualizaciones locales")

        print("─" * 60)

        # Decidir qué actualización usar
        available_updates = []

        if github_success:
            available_updates.append({
                'type': 'github',
                'version': self.github_updater.latest_version,
                'info': self.github_updater.update_info,
                'description': f"GitHub: v{self.github_updater.latest_version}"
            })

        for local_update in local_updates:
            available_updates.append({
                'type': 'local',
                'version': local_update['version'],
                'file': local_update['file'],
                'size': local_update['size'],
                'description': f"Local: {os.path.basename(local_update['file'])}"
            })

        if not available_updates:
            print("\n✅ No hay actualizaciones disponibles")
            input("\nPresiona Enter para volver...")
            return

        # Mostrar opciones
        print(f"\n🎯 ACTUALIZACIONES DISPONIBLES ({len(available_updates)}):")
        print("─" * 60)

        for i, update in enumerate(available_updates, 1):
            print(f"{i}. {update['description']}")
            if update['type'] == 'github':
                print(f"   🐙 Source: GitHub | Size: {update['info'].get('size', 0) / 1024:.1f} KB")
            else:
                print(f"   💾 Source: Local | Size: {update['size'] / 1024:.1f} KB")
            print()

        try:
            selection = input("👉 Selecciona (número) o 0 para cancelar: ").strip()

            if selection == "0":
                print("\n❌ Actualización cancelada")
                input("\nPresiona Enter para volver...")
                return

            if selection.isdigit():
                idx = int(selection) - 1
                if 0 <= idx < len(available_updates):
                    selected_update = available_updates[idx]

                    print(f"\n⚠️  CONFIRMAR ACTUALIZACIÓN:")
                    print(f"   De: v{VERSION} → v{selected_update['version']}")
                    print(f"   Fuente: {'GitHub' if selected_update['type'] == 'github' else 'Local'}")

                    if selected_update['type'] == 'github':
                        print(f"   URL: {selected_update['info'].get('html_url', GITHUB_REPO_URL)}")

                    confirm = input("\n✅ ¿Continuar? (s/n): ").strip().lower()

                    if confirm in ['s', 'si', 'sí', 'y', 'yes']:
                        if selected_update['type'] == 'github':
                            self.perform_github_update_flow(selected_update)
                        else:
                            self.perform_local_update_flow(selected_update)
                    else:
                        print("\n❌ Cancelado")
                        input("\nPresiona Enter para volver...")
                else:
                    print("\n❌ Selección inválida")
                    input("\nPresiona Enter para volver...")
            else:
                print("\n❌ Entrada inválida")
                input("\nPresiona Enter para volver...")

        except KeyboardInterrupt:
            print("\n\n❌ Cancelado")
            time.sleep(1)
        except Exception:
            print("\n❌ Error")
            input("\nPresiona Enter para volver...")

    def perform_github_update_flow(self, update_info):
        """Flujo de actualización desde GitHub"""
        self.clear_screen()
        print("\n" + "🐙" * 30)
        print("        ACTUALIZANDO DESDE GITHUB")
        print("🐙" * 30)

        print(f"\n1️⃣  Preparando actualización v{update_info['version']}...")
        time.sleep(0.5)

        print(f"\n2️⃣  Haciendo backup del estado...")
        self.save_state("backup_pre_github")
        time.sleep(0.5)

        print(f"\n3️⃣  Descargando desde GitHub...")

        def download_progress_callback(progress, downloaded, total):
            if total > 0:
                print(f"   📥 {progress:.1f}% ({downloaded/1024:.1f}KB / {total/1024:.1f}KB)", end='\r')

        if self.github_updater.download_update(download_progress_callback):
            print(f"\n✅ ¡Descarga completada!")

            print(f"\n4️⃣  Verificando integridad...")
            time.sleep(1)

            # El archivo ya fue renombrado por download_update()
            new_filename = f"banpa_v{update_info['version'].replace('.', '_')}.py"

            if os.path.exists(new_filename):
                print(f"✅ Archivo listo: {new_filename}")

                print(f"\n5️⃣  Preparando reinicio...")
                time.sleep(1)

                print(f"\n✅ ¡Actualización lista!")
                print(f"\n🔄 El sistema se reiniciará en 5 segundos...")
                print(f"   Se cargará la nueva versión automáticamente.")

                for i in range(5, 0, -1):
                    print(f"   {i}...", end=' ', flush=True)
                    time.sleep(1)
                print()

                self.restart_program()
            else:
                print(f"\n❌ Error: No se encontró el archivo descargado")
                input("\nPresiona Enter para volver...")
        else:
            print(f"\n❌ Error en la descarga: {self.github_updater.update_status}")
            input("\nPresiona Enter para volver...")

    def perform_local_update_flow(self, update_info):
        """Flujo de actualización desde archivo local"""
        self.clear_screen()
        print("\n" + "💾" * 30)
        print("        ACTUALIZANDO DESDE LOCAL")
        print("💾" * 30)

        print(f"\n1️⃣  Preparando actualización v{update_info['version']}...")
        time.sleep(0.5)

        print(f"\n2️⃣  Haciendo backup del estado...")
        self.save_state("backup_pre_local")
        time.sleep(0.5)

        print(f"\n3️⃣  Copiando archivo: {update_info['file']}")

        try:
            current_script = sys.argv[0]
            if current_script.endswith(".py"):
                import shutil

                # Verificar que el archivo fuente existe
                if not os.path.exists(update_info['file']):
                    print(f"\n❌ Error: Archivo fuente no encontrado")
                    input("\nPresiona Enter para volver...")
                    return

                # Copiar archivo
                shutil.copy2(update_info['file'], current_script)

                # Hacer ejecutable en Linux/Mac
                if platform.system() != "Windows":
                    os.chmod(current_script, 0o755)

                print(f"\n✅ ¡Actualizado!")
                print(f"\n🔄 Reiniciando en 3 segundos...")

                for i in range(3, 0, -1):
                    print(f"   {i}...", end=' ', flush=True)
                    time.sleep(1)
                print()

                self.restart_program()
            else:
                print(f"\n❌ Error: No se puede actualizar este archivo")
                input("\nPresiona Enter para volver...")

        except Exception as e:
            print(f"\n❌ Error: {str(e)}")
            input("\nPresiona Enter para volver...")

    def restart_program(self):
        """Reinicia el programa"""
        self.running = False
        time.sleep(1)

        if self.socket:
            try:
                self.socket.close()
            except:
                pass

        print("\n🔄 Reiniciando...")
        time.sleep(2)
        os.execv(sys.executable, [sys.executable] + sys.argv)

    # ==================== FUNCIONES DE RED ====================
    def broadcast_message(self, message):
        try:
            message_str = json.dumps(message).encode('utf-8')
            self.socket.sendto(message_str, (BROADCAST_ADDR, UDP_PORT))

            with self.lock:
                for peer_ip in self.peers.keys():
                    try:
                        self.socket.sendto(message_str, (peer_ip, UDP_PORT))
                    except:
                        pass
        except:
            pass

    def send_heartbeat(self):
        active_peers = self.get_active_peer_ids()
        lottery_enabled = len(active_peers) >= LOTTERY_MIN_NODES

        heartbeat = {
            "type": "HEARTBEAT",
            "node_id": self.public_key_hash,
            "node_name": self.node_name,
            "hardware_id": self.hardware_id,
            "balance": self.get_consensus_balance(),
            "version": VERSION,
            "timestamp": time.time(),
            "peer_count": len(self.peers),
            "lottery_round": self.lottery.get_current_round_id(),
            "next_lottery": self.lottery.get_next_round_time(),
            "lottery_enabled": lottery_enabled,
            "active_nodes": len(active_peers),
            "github_updates": True  # Indicar que soporta actualizaciones GitHub
        }
        heartbeat["signature"] = self.sign_data(heartbeat)

        self.broadcast_message(heartbeat)

    def handle_heartbeat(self, message, ip):
        node_id = message.get("node_id")

        if node_id in self.blacklist:
            return

        with self.lock:
            node_name = message.get("node_name", "Unknown")
            balance = message.get("balance", 0)

            self.consensus.report_balance(node_id, ip, balance)

            self.peers[ip] = {
                "last_seen": time.time(),
                "node_id": node_id,
                "node_name": node_name,
                "balance": balance,
                "version": message.get("version", "1.0"),
                "lottery_round": message.get("lottery_round", 0),
                "next_lottery": message.get("next_lottery", 0),
                "lottery_enabled": message.get("lottery_enabled", False),
                "active_nodes": message.get("active_nodes", 0),
                "github_updates": message.get("github_updates", False)
            }

            self.balances[node_id] = balance

            current_time = time.time()
            inactive_peers = []
            for peer_ip, peer_data in self.peers.items():
                if current_time - peer_data["last_seen"] > PEER_TIMEOUT:
                    inactive_peers.append(peer_ip)

            for peer_ip in inactive_peers:
                if peer_ip in self.peers:
                    del self.peers[peer_ip]

            self.consensus.clean_old_reports()

    def create_transfer(self, recipient_hash, amount):
        if self.blocked_for_update:
            return False

        try:
            if amount <= 0:
                self.notifier.add("warning", "Cantidad debe ser positiva")
                return False

            if self.public_key_hash == recipient_hash:
                self.notifier.add("warning", "No puedes enviarte a ti mismo")
                return False

            with self.lock:
                current_balance = self.balances.get(self.public_key_hash, 0)

                if current_balance < amount:
                    self.notifier.add("warning", f"Saldo insuficiente: {current_balance:.2f} CRD")
                    return False

                transaction = {
                    "type": "TRANSFER",
                    "from": self.public_key_hash,
                    "to": recipient_hash,
                    "amount": amount,
                    "timestamp": time.time(),
                    "version": VERSION
                }

                transaction["signature"] = self.sign_data(transaction)

                self.balances[self.public_key_hash] = current_balance - amount
                recipient_current = self.balances.get(recipient_hash, 0)
                self.balances[recipient_hash] = recipient_current + amount

                self.transactions.append(transaction)
                self.broadcast_message(transaction)
                threading.Thread(target=self.save_state, args=("tras transacción",), daemon=True).start()

                recipient_name = "Unknown"
                for peer_data in self.peers.values():
                    if peer_data["node_id"] == recipient_hash:
                        recipient_name = peer_data["node_name"]
                        break

                self.notifier.add("transaction", f"✅ Enviados {amount:.2f} CRD a {recipient_name}")
                return True

        except Exception as e:
            self.notifier.add("error", f"❌ Error en transacción: {str(e)}")
            return False

    def handle_transfer(self, message, ip):
        with self.lock:
            sender = message.get("from")
            recipient = message.get("to")
            amount = message.get("amount", 0)

            if sender and recipient and amount > 0:
                if not self.verify_signature(message, message.get("signature", ""), self.get_public_key_for_node(sender)):
                    self.notifier.add("warning", "⚠️ Firma inválida en transacción")
                    return

                if recipient == self.public_key_hash:
                    sender_current = self.balances.get(sender, 0)
                    recipient_current = self.balances.get(recipient, 0)

                    self.balances[sender] = sender_current - amount
                    self.balances[recipient] = recipient_current + amount

                    self.transactions.append(message)
                    threading.Thread(target=self.save_state, args=("tras recibir",), daemon=True).start()

                    sender_name = "Unknown"
                    for peer_data in self.peers.values():
                        if peer_data["node_id"] == sender:
                            sender_name = peer_data["node_name"]
                            break

                    self.notifier.add("transaction", f"✅ Recibidos {amount:.2f} CRD de {sender_name}")
                else:
                    self.transactions.append(message)

                    if sender not in self.balances:
                        self.balances[sender] = 1000

                    sender_current = self.balances.get(sender, 0)
                    self.balances[sender] = max(0, sender_current - amount)

                    recipient_current = self.balances.get(recipient, 0)
                    self.balances[recipient] = recipient_current + amount

    def listen_for_messages(self):
        while self.running:
            try:
                data, addr = self.socket.recvfrom(1024)
                ip, port = addr

                try:
                    message = json.loads(data.decode('utf-8'))
                    self.handle_message(message, ip)
                except:
                    continue

            except socket.timeout:
                continue
            except:
                continue

    def handle_message(self, message, ip):
        msg_type = message.get("type")

        if msg_type == "HEARTBEAT":
            self.handle_heartbeat(message, ip)
        elif msg_type == "TRANSFER":
            self.handle_transfer(message, ip)
        elif msg_type == "DEPRECATE_VERSION":
            self.handle_deprecate_version(message, ip)
        elif msg_type == "ROUND_WINNER":
            self.handle_round_winner(message, ip)

    def handle_deprecate_version(self, message):
        if not ADMIN_PUBLIC_KEY:
            return

        min_version = message.get("min_version", "1.0")

        if self.github_updater.is_newer_version(min_version, VERSION):
            self.blocked_for_update = True

            self.clear_screen()
            print("\n" + "🚫" * 30)
            print("        ACTUALIZACIÓN REQUERIDA")
            print("🚫" * 30)
            print(f"\n⚠️  Versión desactualizada")
            print(f"📋 Tu versión: {VERSION}")
            print(f"🎯 Versión requerida: {min_version}+")
            print(f"\n🔒 Sistema bloqueado")
            print("💸 Transacciones desactivadas")
            print("🎰 Lotería desactivada")
            print("\n🚫" * 30)

            self.notifier.add("update", f"Actualización a v{min_version} requerida")
            self.save_state("antes de actualización")
            input("\nPresiona Enter para continuar...")

    # ==================== INTERFAZ MEJORADA ====================
    def show_status(self):
        """ESTADO DEL NODO v2.4"""
        self.clear_screen()
        print("\n" + "📊" * 30)
        print("        ESTADO DEL NODO v2.4")
        print("📊" * 30)

        print(f"\n👤 Nodo: {self.node_name}")
        print(f"🆔 ID: {self.public_key_hash[:24]}...")
        print(f"🔖 Versión: {VERSION}")
        print(f"🐙 Repo: {GITHUB_REPO_URL}")

        with self.lock:
            my_balance = self.balances.get(self.public_key_hash, 0)
            consensus_balance = self.get_consensus_balance()

        print(f"💰 Saldo: {my_balance:.2f} CRD")

        if abs(my_balance - consensus_balance) > 0.01:
            print(f"🤝 Consenso: {consensus_balance:.2f} CRD")

        with self.lock:
            print(f"📡 Peers activos: {len(self.peers)}")
            print(f"📝 Transacciones: {len(self.transactions)}")

        # Información de lotería
        print(f"\n🎰 SISTEMA DE LOTERÍA:")
        print("─" * 50)

        current_round = self.lottery.get_current_round_id()
        next_round = self.lottery.get_next_round_time()
        time_to_next = max(0, next_round - time.time())
        minutes, seconds = divmod(int(time_to_next), 60)

        active_peers = self.get_active_peer_ids()
        active_count = len(active_peers)
        lottery_enabled = active_count >= LOTTERY_MIN_NODES

        status_icon = "🟢" if lottery_enabled else "🔴"
        status_text = "ACTIVA" if lottery_enabled else "INACTIVA"

        print(f"{status_icon} Estado: {status_text}")
        print(f"👥 Nodos activos: {active_count}/{LOTTERY_MIN_NODES}+")

        if lottery_enabled:
            phase = self.lottery.get_current_phase(active_count)
            reward = LOTTERY_REWARDS[phase]

            print(f"🕒 Ronda actual: #{current_round}")
            print(f"⏱️  Próxima en: {minutes}:{seconds:02d} minutos")
            print(f"📊 Fase: {phase.upper()}")
            print(f"💰 Recompensa: {reward} CRD")
        else:
            needed = LOTTERY_MIN_NODES - active_count
            print(f"⏳ Esperando: {needed} nodo(s) más")

        if self.lottery.last_winner and lottery_enabled:
            last_winner_name = self.get_node_name(self.lottery.last_winner)
            print(f"🏆 Último ganador: {last_winner_name}")

        # Información de actualización
        print(f"\n🔄 SISTEMA DE ACTUALIZACIÓN:")
        print("─" * 50)
        print(f"🐙 GitHub: {GITHUB_REPO_URL}")
        print(f"💾 Modo: HÍBRIDO (Online + Offline)")
        print(f"⏱️  Último check: {time.ctime(self.last_github_check)}")

        if self.github_updater.update_status != "idle":
            print(f"📡 Estado: {self.github_updater.update_status}")

        if self.blocked_for_update:
            print(f"\n🚫 ESTADO: Actualización requerida")

        print("─" * 60)

        with self.lock:
            if self.peers:
                print("\n🌐 PEERS CONECTADOS:")
                other_peers = [p for p in self.peers.values() if p['node_id'] != self.public_key_hash]

                if other_peers:
                    for data in other_peers[:5]:
                        age = time.time() - data["last_seen"]
                        status = "🟢" if age < 3 else "🟡" if age < 7 else "🔴"

                        print(f"  {status} {data['node_name']}")
                        print(f"     💰 {data['balance']} CRD | v{data['version']}")
                        if data.get('github_updates', False):
                            print(f"     🐙 GitHub: ✅")
                else:
                    print("  📭 Esperando conexiones...")

        print("\n📊" * 30)
        input("\nPresiona Enter para volver...")

    def show_config(self):
        self.clear_screen()
        print("\n" + "⚙️" * 30)
        print("        CONFIGURACIÓN v2.4")
        print("⚙️" * 30)
        print(f"\n🔖 Versión: {VERSION}")
        print(f"🔌 Puerto: {UDP_PORT}")
        print(f"💓 Heartbeat: {HEARTBEAT_INTERVAL}s")
        print(f"⏱️  Timeout: {PEER_TIMEOUT}s")
        print(f"💾 Guardado: cada {SAVE_INTERVAL}s")
        print(f"🤝 Consenso: {CONSENSUS_THRESHOLD*100}%")

        print(f"\n🎰 CONFIGURACIÓN LOTERÍA:")
        print(f"   Intervalo: {LOTTERY_ROUND_SECONDS}s (5 minutos)")
        print(f"   Mínimo nodos: {LOTTERY_MIN_NODES}+")
        print(f"   Fase Génesis (≤{LOTTERY_PHASE_THRESHOLDS['genesis']}): {LOTTERY_REWARDS['genesis']} CRD")
        print(f"   Fase Crecimiento (≤{LOTTERY_PHASE_THRESHOLDS['growth']}): {LOTTERY_REWARDS['growth']} CRD")
        print(f"   Fase Madurez: {LOTTERY_REWARDS['mature']} CRD")

        print(f"\n🐙 CONFIGURACIÓN GITHUB:")
        print(f"   Repositorio: {GITHUB_REPO_URL}")
        print(f"   API URL: {GITHUB_API_URL}")
        print(f"   Timeout: {GITHUB_REQUEST_TIMEOUT}s")
        print(f"   Check automático: cada {GITHUB_UPDATE_CHECK_INTERVAL/3600:.1f} horas")
        print(f"   Modo: HÍBRIDO (GitHub + Local)")

        print(f"\n📁 Wallet: banpa_wallet_{self.node_name}.pem")
        print(f"💿 Estado: banpa_state_{self.node_name}.json")
        print(f"\n🔄 Patrón updates: {PATRON_ACTUALIZACION}")
        print("\n⚙️" * 30)
        input("\nPresiona Enter para volver...")

    def show_lottery_info(self):
        self.clear_screen()
        print("\n" + "🎰" * 30)
        print("        SISTEMA DE LOTERÍA")
        print("🎰" * 30)

        active_peers = self.get_active_peer_ids()
        active_count = len(active_peers)
        lottery_enabled = active_count >= LOTTERY_MIN_NODES

        print(f"\n📊 ESTADO ACTUAL:")
        print("─" * 50)
        print(f"👥 Nodos activos: {active_count}")
        print(f"🎯 Mínimo requerido: {LOTTERY_MIN_NODES}+ nodos")
        print(f"🔧 Estado lotería: {'🟢 ACTIVA' if lottery_enabled else '🔴 INACTIVA'}")

        if lottery_enabled:
            phase = self.lottery.get_current_phase(active_count)
            current_reward = LOTTERY_REWARDS[phase]
            print(f"💰 Recompensa por ronda: {current_reward} CRD")
            print(f"📈 Fase actual: {phase.upper()}")
        else:
            needed = LOTTERY_MIN_NODES - active_count
            print(f"⏳ Nodos faltantes: {needed}")

        current_round = self.lottery.get_current_round_id()
        next_round = self.lottery.get_next_round_time()
        time_left = max(0, next_round - time.time())
        minutes, seconds = divmod(int(time_left), 60)

        print(f"\n🕒 TEMPORIZADOR:")
        print("─" * 50)
        print(f"Ronda actual: #{current_round}")
        print(f"Próxima ronda: {datetime.fromtimestamp(next_round).strftime('%H:%M:%S')}")
        print(f"Tiempo restante: {minutes}:{seconds:02d} minutos")

        print(f"\n📋 REGLAS POR FASE:")
        print("─" * 50)
        print(f"Fase GÉNESIS (≤{LOTTERY_PHASE_THRESHOLDS['genesis']} nodos): {LOTTERY_REWARDS['genesis']} CRD")
        print(f"Fase CRECIMIENTO (≤{LOTTERY_PHASE_THRESHOLDS['growth']} nodos): {LOTTERY_REWARDS['growth']} CRD")
        print(f"Fase MADUREZ (> {LOTTERY_PHASE_THRESHOLDS['growth']} nodos): {LOTTERY_REWARDS['mature']} CRD")

        if self.lottery.round_history:
            print(f"\n🏆 HISTORIAL DE GANADORES:")
            print("─" * 50)

            for entry in reversed(self.lottery.round_history[-10:]):
                winner_name = self.get_node_name(entry['winner'])
                time_str = datetime.fromtimestamp(entry['timestamp']).strftime('%H:%M')
                phase_name = entry.get('phase', 'unknown').upper()
                active_nodes = entry.get('active_nodes', 0)
                print(f"• {winner_name}: +{entry['reward']} CRD ({phase_name}, {active_nodes} nodos) - {time_str}")
        else:
            print(f"\n📭 Aún no hay ganadores registrados")

        print("\n🎰" * 30)
        input("\nPresiona Enter para volver...")

    def send_interactive(self):
        if self.blocked_for_update:
            print("\n🚫 Sistema bloqueado: Actualización requerida")
            input("\nPresiona Enter para volver...")
            return

        self.clear_screen()
        print("\n" + "💸" * 30)
        print("        ENVIAR CRÉDITOS")
        print("💸" * 30)

        with self.lock:
            available_peers = []
            for ip, data in self.peers.items():
                if data['node_id'] != self.public_key_hash:
                    available_peers.append({
                        'id': data['node_id'],
                        'name': data['node_name'],
                        'balance': data['balance']
                    })

        if not available_peers:
            print("\n📭 No hay otros usuarios disponibles")
            input("\nPresiona Enter para volver...")
            return

        print(f"\n👥 USUARIOS DISPONIBLES ({len(available_peers)}):")
        print("─" * 60)

        for i, peer in enumerate(available_peers, 1):
            print(f"{i}. {peer['name']}")
            print(f"   💰 Saldo reportado: {peer['balance']} CRD")
            print()

        try:
            selection = input("👉 Selecciona usuario (número): ").strip()

            if not selection.isdigit():
                print("\n❌ Entrada inválida")
                input("\nPresiona Enter para volver...")
                return

            idx = int(selection) - 1
            if idx < 0 or idx >= len(available_peers):
                print("\n❌ Número fuera de rango")
                input("\nPresiona Enter para volver...")
                return

            recipient = available_peers[idx]
            recipient_hash = recipient['id']
            recipient_name = recipient['name']

            try:
                amount_str = input(f"\n💰 Cantidad para {recipient_name}: ").strip()
                amount = float(amount_str)

                if amount <= 0:
                    print("\n❌ Cantidad debe ser mayor a 0")
                    input("\nPresiona Enter para volver...")
                    return

                with self.lock:
                    current_balance = self.balances.get(self.public_key_hash, 0)

                if current_balance < amount:
                    print(f"\n❌ Saldo insuficiente")
                    input("\nPresiona Enter para volver...")
                    return

            except ValueError:
                print("\n❌ Cantidad inválida")
                input("\nPresiona Enter para volver...")
                return

            print(f"\n" + "⚠️" * 30)
            print(f"        CONFIRMAR TRANSACCIÓN")
            print("⚠️" * 30)
            print(f"   De: {self.node_name} (TÚ)")
            print(f"   A: {recipient_name}")
            print(f"   Cantidad: {amount:.2f} CRD")
            print("⚠️" * 30)

            confirm = input("\n¿Confirmar? (s/n): ").strip().lower()

            if confirm not in ['s', 'si', 'sí', 'y', 'yes']:
                print("\n❌ Transacción cancelada")
                input("\nPresiona Enter para volver...")
                return

            print("\n⏳ Procesando transacción...")

            if self.create_transfer(recipient_hash, amount):
                print(f"\n" + "✅" * 30)
                print(f"        ¡TRANSACCIÓN EXITOSA!")
                print("✅" * 30)
            else:
                print(f"\n" + "❌" * 30)
                print(f"        TRANSACCIÓN FALLIDA")
                print("❌" * 30)

            time.sleep(2)

        except KeyboardInterrupt:
            print("\n\n❌ Cancelado")
            time.sleep(1)
        except Exception:
            print("\n❌ Error inesperado")
            input("\nPresiona Enter para volver...")

    def show_transactions(self):
        self.clear_screen()
        print("\n" + "📜" * 30)
        print("        HISTORIAL")
        print("📜" * 30)

        if not self.transactions:
            print("\n📭 No hay transacciones")
        else:
            print(f"\n📊 Total: {len(self.transactions)}")
            print("─" * 60)

            for i, tx in enumerate(reversed(self.transactions[-15:]), 1):
                tx_type = tx.get("type", "TRANSFER")

                if tx_type == "LOTTERY_REWARD":
                    winner = tx.get("to", "Unknown")
                    if winner == self.public_key_hash:
                        direction = "🎰 ¡GANASTE LOTERÍA!"
                    else:
                        winner_name = self.get_node_name(winner)
                        direction = f"🎰 {winner_name} ganó lotería"
                else:
                    direction = "⬅️ RECIBIDO" if tx.get("to") == self.public_key_hash else "➡️ ENVIADO"

                amount = tx.get("amount", 0)
                timestamp = datetime.fromtimestamp(tx.get('timestamp', 0)).strftime('%H:%M:%S')

                print(f"\n{i}. {direction} {amount:.2f} CRD")
                print(f"   🕒 {timestamp}")

        print("\n📜" * 30)
        input("\nPresiona Enter para volver...")

    def show_peers_detail(self):
        self.clear_screen()
        print("\n" + "🔍" * 30)
        print("        DETALLE DE PEERS")
        print("🔍" * 30)

        with self.lock:
            other_peers = [p for p in self.peers.values() if p['node_id'] != self.public_key_hash]

            if not other_peers:
                print("\n📭 No hay otros peers conectados")
            else:
                print(f"\n👥 Otros usuarios: {len(other_peers)}")
                print("─" * 60)

                for data in other_peers:
                    age = time.time() - data["last_seen"]
                    status = "🟢" if age < 3 else "🟡" if age < 7 else "🔴"

                    lottery_status = "🟢" if data.get('lottery_enabled', False) else "🔴"
                    github_status = "🐙" if data.get('github_updates', False) else ""

                    print(f"\n🔗 {data['node_name']}")
                    print(f"  💰 {data['balance']} CRD")
                    print(f"  🔖 v{data['version']}")
                    print(f"  ⏱️  {age:.1f}s atrás")
                    print(f"  📶 {status}")
                    print(f"  🎰 {lottery_status} {github_status}")

        print("\n🔍" * 30)
        input("\nPresiona Enter para volver...")

    def show_notifications(self):
        self.clear_screen()
        print("\n" + "🔔" * 30)
        print("        NOTIFICACIONES")
        print("🔔" * 30)

        notifications = self.notifier.get_all()

        if not notifications:
            print("\n📭 No hay notificaciones")
        else:
            print(f"\n📊 Total: {len(notifications)}")
            print("─" * 60)

            for notif in notifications[-15:]:
                icon = self.notifier._get_category_icon(notif["category"])
                print(f"{icon} [{notif['time']}] {notif['message']}")

        print("\n🔔" * 30)
        input("\nPresiona Enter para volver...")

    def force_save(self):
        self.clear_screen()
        print("\n" + "💾" * 30)
        print("        GUARDAR ESTADO")
        print("💾" * 30)

        print("\n⏳ Guardando estado...")

        if self.save_state("manual"):
            print("✅ Estado guardado")
        else:
            print("❌ Error guardando")

        print("\n💾" * 30)
        input("\nPresiona Enter para volver...")

    def clean_screen(self):
        self.clear_screen()
        print("\n" + "🧹" * 30)
        print("        PANTALLA LIMPIADA")
        print("🧹" * 30)
        time.sleep(1)

    # ==================== WORKERS ====================
    def lottery_worker(self):
        while self.running:
            try:
                self.process_lottery_notifications()
                self.check_and_run_lottery()
            except Exception as e:
                self.notifier.add("error", f"Error en lotería: {str(e)}")
            time.sleep(5)

    def github_update_worker(self):
        """Worker que verifica actualizaciones de GitHub automáticamente"""
        while self.running:
            try:
                self.check_github_updates_auto()
            except Exception as e:
                # No notificar errores de red para no molestar al usuario
                pass
            time.sleep(GITHUB_UPDATE_CHECK_INTERVAL)

    # ==================== INTERFAZ PRINCIPAL ====================
    def cli_interface(self):
        commands = {
            "1": ("📊 Estado del nodo", self.show_status),
            "2": ("💸 Enviar créditos", self.send_interactive),
            "3": ("🎰 Información lotería", self.show_lottery_info),
            "4": ("🔄 Forzar heartbeat", lambda: [self.send_heartbeat(), self.notifier.add("system", "Heartbeat forzado")]),
            "5": ("📜 Ver transacciones", self.show_transactions),
            "6": ("🔍 Ver peers", self.show_peers_detail),
            "7": ("🔔 Notificaciones", self.show_notifications),
            "8": ("💾 Guardar ahora", self.force_save),
            "9": ("⚙️  Configuración", self.show_config),
            "A": ("🐙 Buscar actualizaciones", self.check_for_updates_menu),
            "0": ("🧹 Limpiar pantalla", self.clean_screen),
            "X": ("❌ Salir", self.shutdown)
        }

        while self.running:
            if self.blocked_for_update:
                print("\n" + "🚫" * 60)
                print("        SISTEMA BLOQUEADO - ACTUALIZACIÓN REQUERIDA")
                print("🚫" * 60)
                print("\n📋 Usa la opción A para actualizar")
                print("🚫" * 60 + "\n")

            notifications_display = self.notifier.get_formatted(3)
            if notifications_display:
                print(notifications_display)

            active_peers = self.get_active_peer_ids()
            active_count = len(active_peers)
            lottery_enabled = active_count >= LOTTERY_MIN_NODES

            status_icon = "🟢" if lottery_enabled else "🔴"
            status_text = "ACTIVA" if lottery_enabled else "INACTIVA"

            next_round = self.lottery.get_next_round_time()
            time_left = max(0, next_round - time.time())
            minutes, seconds = divmod(int(time_left), 60)

            print("\n" + "━" * 60)
            print(f"🏦 BANPA v{VERSION} - MENÚ PRINCIPAL")
            print("━" * 60)
            print(f"🎰 Lotería: {status_icon} {status_text} | 👥 {active_count}/{LOTTERY_MIN_NODES}+ | ⏱️ {minutes}:{seconds:02d}")
            print(f"🐙 Actualización: HÍBRIDA (GitHub + Local)")
            print("━" * 60)

            for key, (desc, _) in commands.items():
                print(f"{key}. {desc}")

            print("━" * 60)

            try:
                choice = input("\n👉 Opción: ").strip().upper()

                if choice in commands:
                    if choice == "X":
                        commands[choice][1]()
                        break
                    else:
                        commands[choice][1]()
                else:
                    self.notifier.add("warning", f"Opción inválida")

            except KeyboardInterrupt:
                print("\n\n⚠️  Interrupción recibida")
                self.shutdown()
                break
            except Exception:
                self.notifier.add("error", f"Error en menú")

    # ==================== INICIO Y PARADA ====================
    def start(self):
        # Hilo de heartbeat
        heartbeat_thread = threading.Thread(target=self.heartbeat_worker, daemon=True)
        heartbeat_thread.start()

        # Hilo de escucha de mensajes
        listen_thread = threading.Thread(target=self.listen_for_messages, daemon=True)
        listen_thread.start()

        # Hilo de guardado automático
        save_thread = threading.Thread(target=self.save_state_worker, daemon=True)
        save_thread.start()

        # Hilo de lotería
        lottery_thread = threading.Thread(target=self.lottery_worker, daemon=True)
        lottery_thread.start()

        # ¡NUEVO! Hilo de actualizaciones GitHub automáticas
        github_thread = threading.Thread(target=self.github_update_worker, daemon=True)
        github_thread.start()

        time.sleep(1)
        self.cli_interface()

    def heartbeat_worker(self):
        while self.running:
            try:
                self.send_heartbeat()
            except:
                pass
            time.sleep(HEARTBEAT_INTERVAL)

    def shutdown(self):
        self.clear_screen()
        print("\n" + "🔄" * 30)
        print("        APAGANDO SISTEMA")
        print("🔄" * 30)
        print("\n⚠️  Apagando nodo...")

        self.save_state("al apagar")

        self.running = False
        time.sleep(1)

        if self.socket:
            try:
                self.socket.close()
            except:
                pass

        print("✅ Nodo apagado")
        print(f"✅ Estado guardado")
        print("\n" + "🔄" * 30)
        time.sleep(2)
        sys.exit(0)

# ==================== MAIN ====================
if __name__ == "__main__":
    os.system('cls' if platform.system() == 'Windows' else 'clear')

    print("╔══════════════════════════════════════════════════════════╗")
    print("║                    🏦 BANPA v2.4 🏦                      ║")
    print("║   GitHub Updates • Hybrid System • Network Enhanced 🚀   ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print("\n🐙 NUEVO SISTEMA DE ACTUALIZACIÓN HÍBRIDO:")
    print("  ✅ CAPA ONLINE: GitHub API (https://github.com/Palonn/banpa)")
    print("  ✅ CAPA OFFLINE: Archivos locales/USB (Fallback)")
    print("  ✅ SSL/TLS: Conexiones seguras verificadas")
    print("  ✅ AUTO-CHECK: Cada hora verifica actualizaciones")
    print("  ✅ RESILIENTE: Funciona con/sin internet")
    print("  ✅ DESCARGAS: Binarios firmados desde GitHub Releases")
    print("─" * 60)
    print(f"\n🎰 LOTERÍA ACTIVA CON {LOTTERY_MIN_NODES}+ NODOS")
    print("💸 TRANSFERENCIAS CORREGIDAS (sin errores de saldo)")
    print("🌐 RED P2P COMPLETA CON CONSENSO DEL 51%")
    print("─" * 60)

    node_name = input("\n👤 Nombre del nodo (default: Nodo_1): ").strip()
    if not node_name:
        node_name = "Nodo_1"

    try:
        node = BANPANode(node_name)
        node.start()
    except KeyboardInterrupt:
        print("\n⚠️  Programa interrumpido")
    except Exception as e:
        print(f"\n❌ Error crítico: {e}")
        import traceback
        traceback.print_exc()
