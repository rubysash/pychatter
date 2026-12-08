"""Experimental, not used by the app; AES-CBC without authentication; see README Todo: encryption"""
import base64
import os
import sqlite3
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend
from functools import lru_cache


class DBManager:
    def __init__(self, db_path: str, password: str):
        """
        Initialize the database manager with encryption capabilities.
        :param db_path: Path to the SQLite database file.
        :param password: Password for encryption and decryption.
        """
        if len(password) < 14:
            raise ValueError("Password must be at least 14 characters.")
        self.db_path = db_path
        self.password = password.encode('utf-8')
        self._common_salt = os.urandom(16)
        self._common_key = self._derive_key(self._common_salt)

    @lru_cache(maxsize=1000)
    def _derive_key(self, salt: bytes) -> bytes:
        kdf = PBKDF2HMAC(
            algorithm=SHA256(),
            length=32,
            salt=salt,
            iterations=100_000,
            backend=default_backend(),
        )
        return kdf.derive(self.password)

    def _encrypt_string(self, plain_text: str, critical: bool = False) -> str:
        """
        Encrypt a string using AES encryption.
        :param plain_text: Text to encrypt.
        :param critical: Use unique salt if True.
        :return: Base64-encoded encrypted string.
        """
        if not plain_text or plain_text.isspace():
            plain_text = " "

        if not critical:
            salt = self._common_salt
            key = self._common_key
        else:
            salt = os.urandom(16)
            key = self._derive_key(salt)

        iv = os.urandom(16)
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
        encryptor = cipher.encryptor()

        data = plain_text.encode('utf-8')
        padding_length = 16 - (len(data) % 16)
        padded_data = data + bytes([padding_length] * padding_length)

        encrypted_data = encryptor.update(padded_data) + encryptor.finalize()
        combined_data = salt + iv + encrypted_data
        return base64.b64encode(combined_data).decode('utf-8')

    def _decrypt_string(self, encrypted_text: str) -> str:
        """
        Decrypt a Base64-encoded string encrypted using AES.
        :param encrypted_text: Encrypted text to decrypt.
        :return: Decrypted plain text.
        """
        if not encrypted_text or encrypted_text.isspace():
            return ""

        try:
            combined_data = base64.b64decode(encrypted_text)
            salt = combined_data[:16]
            iv = combined_data[16:32]
            ciphertext = combined_data[32:]

            key = self._derive_key(salt)
            cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
            decryptor = cipher.decryptor()

            decrypted_data = decryptor.update(ciphertext) + decryptor.finalize()
            padding_length = decrypted_data[-1]
            if padding_length > 16:
                raise ValueError("Invalid padding")
            return decrypted_data[:-padding_length].decode('utf-8')
        except Exception as e:
            print(f"Decryption error: {str(e)}")
            return ""

    def save_message(self, timestamp: str, ip: str, port: int, message: str):
        """
        Encrypt and save a message to the database.
        """
        encrypted_message = self._encrypt_string(message)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO messages (timestamp, ip, port, message) VALUES (?, ?, ?, ?)",
            (timestamp, ip, port, encrypted_message)
        )
        conn.commit()
        conn.close()

    def retrieve_messages(self, ip: str = None):
        """
        Retrieve and decrypt messages from the database.
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        if ip:
            cursor.execute("SELECT timestamp, ip, port, message FROM messages WHERE ip = ?", (ip,))
        else:
            cursor.execute("SELECT timestamp, ip, port, message FROM messages")

        rows = cursor.fetchall()
        conn.close()

        return [
            (timestamp, msg_ip, port, self._decrypt_string(encrypted_message))
            for timestamp, msg_ip, port, encrypted_message in rows
        ]

    def save_connection(self, ip: str, port: int):
        """
        Encrypt and save a connection to the database.
        """
        encrypted_ip = self._encrypt_string(ip)
        encrypted_port = self._encrypt_string(str(port))
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO connections (ip, port) VALUES (?, ?)",
            (encrypted_ip, encrypted_port)
        )
        conn.commit()
        conn.close()

    def retrieve_connections(self):
        """
        Retrieve and decrypt all saved connections from the database.
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT ip, port FROM connections")
        rows = cursor.fetchall()
        conn.close()

        return [
            (self._decrypt_string(encrypted_ip), int(self._decrypt_string(encrypted_port)))
            for encrypted_ip, encrypted_port in rows
        ]
