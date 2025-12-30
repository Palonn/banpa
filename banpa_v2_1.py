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
from datetime import datetime
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.exceptions import InvalidSignature

# ==================== CONFIGURACIÓN ====================
VERSION = "2.2"  # VERSIÓN CON RESTRICCIÓN DE 3+ NODOS
UDP_PORT = 54321
BROADCAST_ADDR = "255.255.255.255"
HEARTBEAT_INTERVAL = 2
PEER_TIMEOUT = 10
ADMIN_PUBLIC_KEY = None
UPDATE_URL = "https://github.com/banpa/updates/releases/latest"
SAVE_INTERVAL = 30
CONSENSUS_THRESHOLD = 0.51  # 51% para consenso
PATRON_ACTUALIZACION = "banpa_v*.py"

# ==================== CONFIGURACIÓN LOTERÍA ====================
LOTTERY_ROUND_SECONDS = 300  # 5 MINUTOS (300 segundos)
LOTTERY_MIN_NODES = 4  # ¡MÍNIMO 4 NODOS PARA LOTERÍA! (más de 3)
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
LOTTERY_BASE_REWARD = 50.0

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
        self.processed_rounds = set()  # Rondas ya procesadas
        self.last_winner = None
        self.last_round_id = None
        self.next_round_time = 0
        self.round_history = []  # Historial de ganadores
        self.pending_notifications = queue.Queue()  # Notificaciones pendientes
        self.lottery_enabled = False  # Estado de la lotería
        self.last_status_check = 0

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
        if not active_peers:
            return None, 0

        # 1. Ordenar nodos para consistencia
        sorted_peers = sorted(active_peers)

        # 2. Crear semilla: round_id + lista de peers
        seed = str(round_id) + "|".join(sorted_peers)

        # 3. Hash determinista
        hash_obj = hashlib.sha256(seed.encode())
        hash_int = int(hash_obj.hexdigest(), 16)

        # 4. Seleccionar ganador
        winner_index = hash_int % len(sorted_peers)
        winner = sorted_peers[winner_index]

        # 5. Calcular recompensa basada en fase
        phase = self.get_current_phase(len(sorted_peers))
        reward = LOTTERY_REWARDS[phase]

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

        # Verificar cada 30 segundos para no saturar
        if current_time - self.last_status_check < 30:
            return self.lottery_enabled

        self.last_status_check = current_time

        # ¡REGLAS NUEVAS! La lotería SOLO funciona con más de 3 nodos
        if active_peer_count >= LOTTERY_MIN_NODES:
            if not self.lottery_enabled:
                self.lottery_enabled = True
                # Notificar activación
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
                # Notificar desactivación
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

        # Agregar al historial
        round_entry = {
            'round_id': round_id,
            'winner': winner,
            'reward': reward,
            'timestamp': time.time(),
            'phase': self.get_current_phase(1)  # Solo para demostración
        }
        self.round_history.append(round_entry)

        # Mantener solo últimos 50
        if len(self.round_history) > 50:
            self.round_history.pop(0)

        # Agregar notificación
        self.pending_notifications.put({
            'type': 'lottery_winner',
            'round_id': round_id,
            'winner': winner,
            'reward': reward,
            'timestamp': time.time()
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
            "lottery": "🎰",  # Icono para lotería general
            "reward": "💰",   # Icono para recompensas
            "lottery_winner": "🏆",  # Icono para ganador de lotería
            "lottery_start": "🎯",    # Icono para inicio de lotería
            "lottery_status": "🔧",   # Icono para cambios de estado
            "lottery_waiting": "⏳"   # Icono para espera de nodos
        }
        return icons.get(category, "📌")

# ==================== CLASE NODO BANPA v2.2 ====================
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
        self.lock = threading.RLock()  # RLock para evitar deadlocks
        self.socket = None
        self.admin_commands_enabled = False
        self.notifier = NotificationSystem()
        self.consensus = ConsensusSystem()
        self.lottery = LotterySystem()  # ¡NUEVO: Sistema de lotería!
        self.last_save_time = time.time()
        self.blocked_for_update = False
        self.last_lottery_check = time.time()
        self.last_lottery_notification = 0
        self.lottery_status_notified = False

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
        print(f"[+] Saldo: {self.get_consensus_balance():.2f} CRD")
        print(f"[+] Peers: 0 (buscando...)")
        print(f"[+] Sistema LOTERÍA v2.2 ACTIVADO")
        print(f"[+] REQUISITO: {LOTTERY_MIN_NODES}+ nodos para lotería")

        # Mostrar estado inicial de lotería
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
        ║    Lotería 4+ Nodos • Restricción Activa • Econ. 🚀     ║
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

            # Cargar rondas procesadas de lotería si existen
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

    def request_balance_consensus(self):
        with self.lock:
            for peer_ip, peer_data in self.peers.items():
                if peer_data['node_id'] != self.public_key_hash:
                    request = {
                        "type": "BALANCE_REQUEST",
                        "target_node": self.public_key_hash,
                        "requester": self.public_key_hash,
                        "timestamp": time.time(),
                        "version": VERSION
                    }
                    request["signature"] = self.sign_data(request)

                    message = json.dumps(request).encode('utf-8')
                    try:
                        self.socket.sendto(message, (peer_ip, UDP_PORT))
                    except:
                        pass

    # ==================== SISTEMA DE LOTERÍA CON RESTRICCIÓN ====================
    def get_active_peer_ids(self):
        """Obtiene lista de IDs de peers activos (incluyéndose a sí mismo)"""
        with self.lock:
            active_peers = [self.public_key_hash]  # Incluirse a sí mismo

            current_time = time.time()
            for peer_data in self.peers.values():
                # Solo peers vistos recientemente (dentro del timeout)
                if current_time - peer_data["last_seen"] < PEER_TIMEOUT:
                    active_peers.append(peer_data["node_id"])

            return list(set(active_peers))  # Eliminar duplicados

    def check_and_run_lottery(self):
        """Verifica si es tiempo de ejecutar una ronda de lotería"""
        current_time = time.time()

        # Verificar cada 10 segundos para eficiencia
        if current_time - self.last_lottery_check < 10:
            return

        self.last_lottery_check = current_time

        # Obtener peers activos
        active_peers = self.get_active_peer_ids()
        active_count = len(active_peers)

        # ACTUALIZAR ESTADO DE LOTERÍA (¡NUEVO!)
        self.lottery.update_lottery_status(active_count)

        # Notificar cambio de estado solo una vez
        if not self.lottery_status_notified:
            if active_count >= LOTTERY_MIN_NODES:
                self.notifier.add("lottery_status", f"🎰 LOTERÍA ACTIVADA ({active_count}/{LOTTERY_MIN_NODES}+ nodos)")
                self.lottery_status_notified = True
            elif active_count < LOTTERY_MIN_NODES:
                self.notifier.add("lottery_status", f"⏸️ LOTERÍA INACTIVA (necesarios {LOTTERY_MIN_NODES}+, actuales: {active_count})")
                self.lottery_status_notified = True

        # ¡IMPORTANTE! Verificar si la lotería está habilitada
        if not self.lottery.is_lottery_enabled():
            # Si no hay suficientes nodos, mostrar notificación periódica
            if current_time - self.last_lottery_notification > 60:  # Cada minuto
                needed = LOTTERY_MIN_NODES - active_count
                if needed > 0:
                    self.notifier.add("lottery_waiting", f"⏳ Esperando {needed} nodo(s) más para lotería ({active_count}/{LOTTERY_MIN_NODES})")
                    self.last_lottery_notification = current_time
            return  # ¡SALIR SI NO HAY SUFICIENTES NODOS!

        # Si llegamos aquí, hay suficientes nodos
        round_id = self.lottery.calculate_round_id(current_time)

        # Si ya procesamos esta ronda, salir
        if self.lottery.is_round_processed(round_id):
            return

        # Notificar 30 segundos antes del sorteo (solo si lotería activa)
        next_round_time = self.lottery.get_next_round_time()
        if current_time >= next_round_time - 30 and current_time < next_round_time - 25:
            if current_time - self.last_lottery_notification > 25:
                self.notifier.add("lottery_start", f"🎯 SORTEO EN 30 SEGUNDOS! ({active_count} nodos)")
                self.last_lottery_notification = current_time

        # Notificar 10 segundos antes
        if current_time >= next_round_time - 10 and current_time < next_round_time - 5:
            if current_time - self.last_lottery_notification > 5:
                self.notifier.add("lottery_start", f"🎯 SORTEO EN 10 SEGUNDOS!")
                self.last_lottery_notification = current_time

        # Ejecutar sorteo si es tiempo y hay suficientes nodos
        if current_time >= next_round_time:
            # Verificar nuevamente que haya suficientes nodos (por seguridad)
            if active_count < LOTTERY_MIN_NODES:
                self.notifier.add("lottery_waiting", f"⏸️ Sorteo cancelado: {active_count}/{LOTTERY_MIN_NODES} nodos")
                return

            # Notificar inicio de sorteo
            self.notifier.add("lottery", f"🎰 ¡SORTEO INICIADO! ({active_count} nodos participando)")

            # Determinar ganador
            winner, reward = self.lottery.determine_winner(round_id, active_peers)

            if winner == self.public_key_hash:
                # ¡SOY EL GANADOR!
                self.handle_lottery_win(round_id, winner, reward, active_peers)
            else:
                # Esperar anuncio del ganador
                # (El ganador real anunciará)
                pass

    def handle_lottery_win(self, round_id, winner, reward, active_peers):
        """Maneja cuando este nodo gana la lotería"""
        # Verificar que haya suficientes nodos (doble verificación)
        if len(active_peers) < LOTTERY_MIN_NODES:
            self.notifier.add("error", "❌ No se puede reclamar premio: nodos insuficientes")
            return

        # Crear mensaje de anuncio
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

        # Auto-reclamar recompensa
        self.process_lottery_reward(round_id, winner, reward)

        # Anunciar a la red
        self.broadcast_message(announcement)

        # Notificar con mensaje especial
        phase = self.lottery.get_current_phase(len(active_peers))
        self.notifier.add("lottery_winner", f"🏆 ¡FELICIDADES! GANASTE {reward} CRD en el sorteo!")
        self.notifier.add("info", f"🎰 Fase: {phase.upper()} | Nodos: {len(active_peers)}/{LOTTERY_MIN_NODES}+")

    def process_lottery_reward(self, round_id, winner, reward):
        """Procesa una recompensa de lotería"""
        with self.lock:
            # Marcar ronda como procesada
            self.lottery.add_processed_round(round_id, winner, reward)

            # Añadir recompensa al balance
            current_balance = self.balances.get(winner, 0)
            self.balances[winner] = current_balance + reward

            # Registrar como transacción especial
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

            # Guardar estado
            threading.Thread(target=self.save_state, args=("tras lotería",), daemon=True).start()

    def handle_round_winner(self, message, ip):
        """Maneja anuncio de ganador de lotería"""
        round_id = message.get("round_id")
        winner = message.get("winner_node_id")
        reward = message.get("reward_amount")
        active_peers = message.get("peer_list", [])
        active_count = len(active_peers) if active_peers else 0

        # ¡NUEVA VERIFICACIÓN! Rechazar si no hay suficientes nodos
        if active_count < LOTTERY_MIN_NODES:
            self.notifier.add("warning", f"⚠️ Anuncio rechazado: solo {active_count}/{LOTTERY_MIN_NODES} nodos")
            return

        # Verificar que no hayamos procesado esta ronda
        if self.lottery.is_round_processed(round_id):
            return

        # Verificar que el anuncio sea correcto
        # Todos los nodos deben poder verificar el ganador independientemente
        calculated_winner, calculated_reward = self.lottery.determine_winner(round_id, active_peers)

        if calculated_winner != winner or abs(calculated_reward - reward) > 0.01:
            self.notifier.add("warning", "⚠️ Anuncio de lotería fraudulento detectado")
            return

        # Verificar que la lotería esté habilitada
        if not self.lottery.is_lottery_enabled():
            self.notifier.add("warning", "⚠️ Lotería desactivada - anuncio ignorado")
            return

        # Procesar recompensa
        self.process_lottery_reward(round_id, winner, reward)

        # Notificar al usuario
        winner_name = "TÚ" if winner == self.public_key_hash else self.get_node_name(winner)
        phase = self.lottery.get_current_phase(active_count)

        if winner == self.public_key_hash:
            self.notifier.add("lottery_winner", f"🏆 ¡GANASTE {reward} CRD en el sorteo!")
        else:
            self.notifier.add("lottery", f"🎰 {winner_name} ganó {reward} CRD ({phase.upper()})")

    def get_public_key_for_node(self, node_id):
        """Obtiene la clave pública de un nodo"""
        # Por ahora, asumimos que todos los peers válidos tienen claves válidas
        for peer_data in self.peers.values():
            if peer_data["node_id"] == node_id:
                return self.public_key

        return self.public_key  # Fallback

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
        # Obtener estado actual de lotería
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
            "lottery_enabled": lottery_enabled,  # Nuevo campo
            "active_nodes": len(active_peers)    # Nuevo campo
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

            # Registrar balance para consenso
            self.consensus.report_balance(node_id, ip, balance)

            # Actualizar información del peer
            self.peers[ip] = {
                "last_seen": time.time(),
                "node_id": node_id,
                "node_name": node_name,
                "balance": balance,
                "version": message.get("version", "1.0"),
                "lottery_round": message.get("lottery_round", 0),
                "next_lottery": message.get("next_lottery", 0),
                "lottery_enabled": message.get("lottery_enabled", False),  # Nuevo campo
                "active_nodes": message.get("active_nodes", 0)             # Nuevo campo
            }

            # Actualizar balance
            self.balances[node_id] = balance

            # Limpiar peers inactivos
            current_time = time.time()
            inactive_peers = []
            for peer_ip, peer_data in self.peers.items():
                if current_time - peer_data["last_seen"] > PEER_TIMEOUT:
                    inactive_peers.append(peer_ip)

            for peer_ip in inactive_peers:
                if peer_ip in self.peers:
                    del self.peers[peer_ip]

            # Limpiar reportes viejos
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
                current_balance = self.get_consensus_balance()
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

                # Actualizar balances
                self.balances[self.public_key_hash] = current_balance - amount
                self.balances[recipient_hash] = self.balances.get(recipient_hash, 0) + amount

                # Guardar transacción
                self.transactions.append(transaction)

                # Enviar a red
                self.broadcast_message(transaction)

                # Guardar estado
                threading.Thread(target=self.save_state, args=("tras transacción",), daemon=True).start()

                # Obtener nombre del destinatario
                recipient_name = "Unknown"
                for peer_data in self.peers.values():
                    if peer_data["node_id"] == recipient_hash:
                        recipient_name = peer_data["node_name"]
                        break

                self.notifier.add("transaction", f"Enviados {amount:.2f} CRD a {recipient_name}")
                return True

        except Exception as e:
            self.notifier.add("error", f"Error en transacción: {str(e)}")
            return False

    def handle_transfer(self, message, ip):
        with self.lock:
            sender = message.get("from")
            recipient = message.get("to")
            amount = message.get("amount", 0)

            if sender and recipient and amount > 0:
                if recipient == self.public_key_hash:
                    if sender not in self.balances:
                        self.balances[sender] = 0

                    current_balance = self.balances.get(recipient, 0)
                    self.balances[recipient] = current_balance + amount

                    self.transactions.append(message)

                    # Guardar en segundo plano
                    threading.Thread(target=self.save_state, args=("tras recibir",), daemon=True).start()

                    # Obtener nombre del remitente
                    sender_name = "Unknown"
                    for peer_data in self.peers.values():
                        if peer_data["node_id"] == sender:
                            sender_name = peer_data["node_name"]
                            break

                    self.notifier.add("transaction", f"Recibidos {amount:.2f} CRD de {sender_name}")
                else:
                    self.transactions.append(message)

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

    # ==================== INTERFAZ MEJORADA ====================
    def show_status(self):
        """ESTADO DEL NODO - CON INFORMACIÓN DE LOTERÍA RESTRINGIDA"""
        self.clear_screen()
        print("\n" + "📊" * 30)
        print("        ESTADO DEL NODO v2.2")
        print("📊" * 30)

        print(f"\n👤 Nodo: {self.node_name}")
        print(f"🆔 ID: {self.public_key_hash[:24]}...")
        print(f"🔖 Versión: {VERSION}")

        # Mostrar balance
        balance = self.get_consensus_balance()
        print(f"💰 Saldo: {balance:.2f} CRD")

        with self.lock:
            print(f"📡 Peers activos: {len(self.peers)}")
            print(f"📝 Transacciones: {len(self.transactions)}")

        # Información de lotería con RESTRICCIÓN
        print(f"\n🎰 SISTEMA DE LOTERÍA (REQUIERE {LOTTERY_MIN_NODES}+ NODOS):")
        print("─" * 50)

        current_round = self.lottery.get_current_round_id()
        next_round = self.lottery.get_next_round_time()
        time_to_next = max(0, next_round - time.time())
        minutes, seconds = divmod(int(time_to_next), 60)

        active_peers = self.get_active_peer_ids()
        active_count = len(active_peers)
        lottery_enabled = active_count >= LOTTERY_MIN_NODES

        # Estado de la lotería
        status_icon = "🟢" if lottery_enabled else "🔴"
        status_text = "ACTIVA" if lottery_enabled else "INACTIVA"

        print(f"{status_icon} Estado: {status_text}")
        print(f"👥 Nodos activos: {active_count}/{LOTTERY_MIN_NODES}+")

        if lottery_enabled:
            phase = self.lottery.get_current_phase(active_count)
            reward = LOTTERY_REWARDS[phase]

            print(f"🕒 Ronda actual: #{current_round}")
            print(f"⏱️  Próxima en: {minutes}:{seconds:02d} minutos")
            print(f"📊 Fase actual: {phase.upper()}")
            print(f"💰 Recompensa: {reward} CRD")

            if active_count < LOTTERY_MIN_NODES:
                print(f"⚠️  Advertencia: Cerca del mínimo ({active_count}/{LOTTERY_MIN_NODES})")
        else:
            needed = LOTTERY_MIN_NODES - active_count
            print(f"⏳ Esperando: {needed} nodo(s) más")
            print(f"⏱️  Tiempo: {minutes}:{seconds:02d} (reloj sigue corriendo)")
            print(f"💰 Recompensa: SUSPENDIDA hasta {LOTTERY_MIN_NODES}+ nodos")

        if self.lottery.last_winner and lottery_enabled:
            last_winner_name = self.get_node_name(self.lottery.last_winner)
            last_reward = LOTTERY_REWARDS.get(self.lottery.get_current_phase(1), 0)
            print(f"🏆 Último ganador: {last_winner_name} ({last_reward} CRD)")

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
                        print(f"     💰 {data['balance']} CRD | ⏱️  {age:.1f}s")
                        # Mostrar si su lotería está activa
                        if data.get('lottery_enabled', False):
                            print(f"     🎰 Lotería: ACTIVA")
                else:
                    print("  📭 Esperando conexiones...")

        print("\n📊" * 30)
        input("\nPresiona Enter para volver...")

    def show_lottery_info(self):
        """MUESTRA INFORMACIÓN DETALLADA DE LA LOTERÍA CON RESTRICCIÓN"""
        self.clear_screen()
        print("\n" + "🎰" * 30)
        print("        SISTEMA DE LOTERÍA (RESTRINGIDO)")
        print("🎰" * 30)

        # Información general
        active_peers = self.get_active_peer_ids()
        active_count = len(active_peers)
        lottery_enabled = active_count >= LOTTERY_MIN_NODES

        print(f"\n📊 ESTADO ACTUAL:")
        print("─" * 50)
        print(f"👥 Nodos activos en red: {active_count}")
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
            print(f"💰 Recompensa: SUSPENDIDA")

        current_round = self.lottery.get_current_round_id()
        next_round = self.lottery.get_next_round_time()
        time_left = max(0, next_round - time.time())
        minutes, seconds = divmod(int(time_left), 60)

        print(f"\n🕒 TEMPORIZADOR:")
        print("─" * 50)
        print(f"Ronda actual: #{current_round}")
        print(f"Próxima ronda: {datetime.fromtimestamp(next_round).strftime('%H:%M:%S')}")
        print(f"Tiempo restante: {minutes}:{seconds:02d} minutos")
        print(f"⏱️  Reloj: {'CORRIENDO' if lottery_enabled else 'EN PAUSA (funcional)'}")

        # Reglas de fases (solo si está activa)
        if lottery_enabled:
            print(f"\n📋 REGLAS POR FASE:")
            print("─" * 50)
            print(f"Fase GÉNESIS (≤{LOTTERY_PHASE_THRESHOLDS['genesis']} nodos): {LOTTERY_REWARDS['genesis']} CRD")
            print(f"Fase CRECIMIENTO (≤{LOTTERY_PHASE_THRESHOLDS['growth']} nodos): {LOTTERY_REWARDS['growth']} CRD")
            print(f"Fase MADUREZ (> {LOTTERY_PHASE_THRESHOLDS['growth']} nodos): {LOTTERY_REWARDS['mature']} CRD")

        # Historial de ganadores (solo si hay historial)
        if self.lottery.round_history:
            print(f"\n🏆 HISTORIAL DE GANADORES:")
            print("─" * 50)

            for entry in reversed(self.lottery.round_history[-10:]):
                winner_name = self.get_node_name(entry['winner'])
                time_str = datetime.fromtimestamp(entry['timestamp']).strftime('%H:%M')
                phase_name = entry.get('phase', 'unknown').upper()
                print(f"• {winner_name}: +{entry['reward']} CRD ({phase_name}) - {time_str}")
        else:
            print(f"\n📭 Aún no hay ganadores registrados")

        # Probabilidades aproximadas (solo si está activa)
        if lottery_enabled and active_count > 0:
            probability = 1.0 / active_count * 100
            expected_per_hour = (current_reward / active_count) * (3600 / LOTTERY_ROUND_SECONDS)

            print(f"\n🎲 ESTADÍSTICAS:")
            print("─" * 50)
            print(f"Probabilidad de ganar: {probability:.1f}%")
            print(f"Recompensa esperada por ronda: {current_reward / active_count:.1f} CRD")
            print(f"Recompensa esperada por hora: {expected_per_hour:.1f} CRD")
        elif not lottery_enabled:
            print(f"\n📊 ESTADÍSTICAS SUSPENDIDAS:")
            print("─" * 50)
            print(f"⏸️  La lotería está inactiva por falta de nodos")
            print(f"👥 Conecta {LOTTERY_MIN_NODES - active_count} nodo(s) más para activar")

        # Notificaciones activas
        print(f"\n🔔 NOTIFICACIONES ACTIVAS:")
        print("─" * 50)
        if lottery_enabled:
            print(f"✅ Aviso 30 segundos antes del sorteo")
            print(f"✅ Aviso 10 segundos antes del sorteo")
            print(f"✅ Anuncio de ganador inmediato")
        else:
            print(f"✅ Notificación cada minuto sobre nodos faltantes")
            print(f"✅ Alerta cuando se alcance el mínimo")
        print(f"✅ Historial guardado automáticamente")

        print("\n🎰" * 30)
        input("\nPresiona Enter para volver...")

    def send_interactive(self):
        """ENVIAR CRÉDITOS - FUNCIONAL Y SIN CONGELACIONES"""
        if self.blocked_for_update:
            print("\n🚫 Sistema bloqueado: Actualización requerida")
            input("\nPresiona Enter para volver...")
            return

        self.clear_screen()
        print("\n" + "💸" * 30)
        print("        ENVIAR CRÉDITOS")
        print("💸" * 30)

        # Obtener lista de peers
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
            print("👤 Conecta otro dispositivo o espera...")
            input("\nPresiona Enter para volver...")
            return

        print(f"\n👥 USUARIOS DISPONIBLES ({len(available_peers)}):")
        print("─" * 60)

        for i, peer in enumerate(available_peers, 1):
            print(f"{i}. {peer['name']}")
            print(f"   💰 Saldo reportado: {peer['balance']} CRD")
            print()

        # Selección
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

            # Cantidad
            try:
                amount_str = input(f"\n💰 Cantidad para {recipient_name}: ").strip()
                amount = float(amount_str)

                if amount <= 0:
                    print("\n❌ Cantidad debe ser mayor a 0")
                    input("\nPresiona Enter para volver...")
                    return

                # Verificar saldo
                current_balance = self.get_consensus_balance()
                if current_balance < amount:
                    print(f"\n❌ Saldo insuficiente")
                    print(f"   Tu saldo: {current_balance:.2f} CRD")
                    input("\nPresiona Enter para volver...")
                    return

            except ValueError:
                print("\n❌ Cantidad inválida")
                input("\nPresiona Enter para volver...")
                return

            # Confirmación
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

            # Procesar
            print("\n⏳ Procesando transacción...")

            if self.create_transfer(recipient_hash, amount):
                print(f"\n" + "✅" * 30)
                print(f"        ¡TRANSACCIÓN EXITOSA!")
                print("✅" * 30)
                print(f"📤 Enviado: {amount:.2f} CRD")
                print(f"👤 Destinatario: {recipient_name}")
                print(f"💾 Estado guardado")
                print("✅" * 30)
            else:
                print(f"\n" + "❌" * 30)
                print(f"        TRANSACCIÓN FALLIDA")
                print("❌" * 30)
                print(f"⚠️  No se pudo completar")
                print("❌" * 30)

            print("\n🔙 Regresando al menú...")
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
                        amount = tx.get("amount", 0)
                    else:
                        winner_name = self.get_node_name(winner)
                        direction = f"🎰 {winner_name} ganó lotería"
                        amount = tx.get("amount", 0)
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

                    lottery_status = "🟢 ACTIVA" if data.get('lottery_enabled', False) else "🔴 INACTIVA"
                    active_nodes = data.get('active_nodes', 0)

                    print(f"\n🔗 {data['node_name']}")
                    print(f"  💰 {data['balance']} CRD")
                    print(f"  🔖 v{data['version']}")
                    print(f"  ⏱️  {age:.1f}s atrás")
                    print(f"  📶 {status}")
                    print(f"  🎰 Lotería: {lottery_status} ({active_nodes}/{LOTTERY_MIN_NODES}+)")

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

    def show_config(self):
        self.clear_screen()
        print("\n" + "⚙️" * 30)
        print("        CONFIGURACIÓN v2.2")
        print("⚙️" * 30)
        print(f"\n🔖 Versión: {VERSION}")
        print(f"🔌 Puerto: {UDP_PORT}")
        print(f"💓 Heartbeat: {HEARTBEAT_INTERVAL}s")
        print(f"⏱️  Timeout: {PEER_TIMEOUT}s")
        print(f"💾 Guardado: cada {SAVE_INTERVAL}s")
        print(f"🤝 Consenso: {CONSENSUS_THRESHOLD*100}%")
        print(f"📁 Wallet: banpa_wallet_{self.node_name}.pem")
        print(f"💿 Estado: banpa_state_{self.node_name}.json")

        # Configuración de lotería CON RESTRICCIÓN
        print(f"\n🎰 CONFIGURACIÓN LOTERÍA (RESTRINGIDA):")
        print(f"   Intervalo: {LOTTERY_ROUND_SECONDS}s (5 minutos)")
        print(f"   Mínimo nodos: {LOTTERY_MIN_NODES}+ (actual: más de 3)")
        print(f"   Notificaciones: ACTIVADAS con restricción")
        print(f"   Fase Génesis (≤{LOTTERY_PHASE_THRESHOLDS['genesis']}): {LOTTERY_REWARDS['genesis']} CRD")
        print(f"   Fase Crecimiento (≤{LOTTERY_PHASE_THRESHOLDS['growth']}): {LOTTERY_REWARDS['growth']} CRD")
        print(f"   Fase Madurez: {LOTTERY_REWARDS['mature']} CRD")

        print(f"\n🔄 Patrón updates: {PATRON_ACTUALIZACION}")
        print("\n⚙️" * 30)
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

    def check_for_updates_menu(self):
        self.clear_screen()
        print("\n" + "🔄" * 30)
        print("        ACTUALIZACIONES")
        print("🔄" * 30)

        print(f"\n📋 Versión actual: {VERSION}")

        if self.blocked_for_update:
            print("🚫 BLOQUEADO: Actualización obligatoria")
            print("📋 Contacta al administrador")
            input("\nPresiona Enter para continuar...")
            return

        print("🔍 Buscando actualizaciones...")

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
                        'size': os.path.getsize(file) if os.path.exists(file) else 0
                    })
        except:
            pass

        if not updates:
            print("\n✅ Estás en la versión más reciente")
            input("\nPresiona Enter para volver...")
            return

        print(f"\n🎯 ACTUALIZACIONES ({len(updates)}):")
        print("─" * 60)

        for i, update in enumerate(updates, 1):
            print(f"{i}. {update['file']}")
            print(f"   🚀 Versión: {update['version']}")
            print()

        try:
            selection = input("👉 Selecciona (número) o 0 para cancelar: ").strip()

            if selection == "0":
                print("\n❌ Cancelado")
                input("\nPresiona Enter para volver...")
                return

            if selection.isdigit():
                idx = int(selection) - 1
                if 0 <= idx < len(updates):
                    selected_update = updates[idx]

                    print(f"\n⚠️  CONFIRMAR:")
                    print(f"   De: v{VERSION} → v{selected_update['version']}")

                    confirm = input("\n✅ ¿Continuar? (s/n): ").strip().lower()

                    if confirm in ['s', 'si', 'sí', 'y', 'yes']:
                        self.perform_update_flow(selected_update)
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

    def extract_version_from_filename(self, filename):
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
        try:
            new_parts = list(map(int, new_version.split('.')))
            current_parts = list(map(int, current_version.split('.')))

            max_len = max(len(new_parts), len(current_parts))
            new_parts.extend([0] * (max_len - len(new_parts)))
            current_parts.extend([0] * (max_len - len(current_parts)))

            return new_parts > current_parts
        except:
            return False

    def perform_update_flow(self, update_info):
        self.clear_screen()
        print("\n" + "🔄" * 30)
        print("        ACTUALIZANDO")
        print("🔄" * 30)

        print(f"\n1️⃣  Preparando...")
        time.sleep(0.5)

        print(f"\n2️⃣  Haciendo backup...")
        self.save_state("backup")
        time.sleep(0.5)

        print(f"\n3️⃣  Aplicando v{update_info['version']}...")

        try:
            current_script = sys.argv[0]
            if current_script.endswith(".py"):
                import shutil
                shutil.copy2(update_info['file'], current_script)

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
                print(f"\n❌ Error")
                input("\nPresiona Enter para volver...")

        except Exception:
            print(f"\n❌ Error")
            input("\nPresiona Enter para volver...")

    def restart_program(self):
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

    def handle_deprecate_version(self, message):
        if not ADMIN_PUBLIC_KEY:
            return

        min_version = message.get("min_version", "1.0")

        if self.is_newer_version(min_version, VERSION):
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

    def clean_screen(self):
        self.clear_screen()
        print("\n" + "🧹" * 30)
        print("        PANTALLA LIMPIADA")
        print("🧹" * 30)
        time.sleep(1)

    def lottery_worker(self):
        """Trabajador que verifica la lotería periódicamente"""
        while self.running:
            try:
                # Procesar notificaciones de lotería pendientes
                self.process_lottery_notifications()

                # Verificar si es tiempo de sorteo (CON RESTRICCIÓN)
                self.check_and_run_lottery()

            except Exception as e:
                self.notifier.add("error", f"Error en lotería: {str(e)}")

            time.sleep(5)  # Verificar cada 5 segundos

    # ==================== INTERFAZ PRINCIPAL v2.2 ====================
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
            "A": ("🔄 Buscar actualizaciones", self.check_for_updates_menu),
            "0": ("🧹 Limpiar pantalla", self.clean_screen),
            "X": ("❌ Salir", self.shutdown)
        }

        while self.running:
            if self.blocked_for_update:
                print("\n" + "🚫" * 60)
                print("        SISTEMA BLOQUEADO - ACTUALIZACIÓN REQUERIDA")
                print("🚫" * 60)
                print("\n📋 Usa la opción 9 para actualizar")
                print("🚫" * 60 + "\n")

            notifications_display = self.notifier.get_formatted(3)
            if notifications_display:
                print(notifications_display)

            # Mostrar información de lotería en tiempo real CON RESTRICCIÓN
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

        # Hilo de lotería con RESTRICCIÓN
        lottery_thread = threading.Thread(target=self.lottery_worker, daemon=True)
        lottery_thread.start()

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
    print("║                    🏦 BANPA v2.2 🏦                      ║")
    print("║   Lotería RESTRINGIDA • Mínimo 4 Nodos • Seguridad 🚀   ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print("\n🎰 NUEVO SISTEMA DE LOTERÍA CON RESTRICCIÓN:")
    print(f"  ✅ Sorteos cada {LOTTERY_ROUND_SECONDS//60} minutos (solo con {LOTTERY_MIN_NODES}+ nodos)")
    print(f"  🔴 LOTERÍA INACTIVA con menos de {LOTTERY_MIN_NODES} nodos")
    print(f"  🟢 LOTERÍA ACTIVA con {LOTTERY_MIN_NODES}+ nodos")
    print("  ⚠️  Prevención de fraudes con verificación doble")
    print("  📊 Notificaciones de estado automáticas")
    print("  ⏳ Avisos cuando faltan nodos")
    print("  🛡️  Rechazo automático de anuncios inválidos")
    print("─" * 60)
    print(f"\n⚠️  IMPORTANTE: Necesitas al menos {LOTTERY_MIN_NODES} nodos activos")
    print(f"   para que la lotería funcione. ¡Invita a más personas!")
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
