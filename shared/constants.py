"""
Central Protocol Definitions and Shared Constants
This module establishes strict, immutable constants for both the TCP control stream
and the custom binary UDP media transport protocol.
"""

# ==========================================
# Network Protocol Identification & Magics
# ==========================================
UDP_MAGIC_BYTE = 0xCA          # First byte of every valid UDP datagram
PROTOCOL_VERSION = 0x01        # Protocol specification version 1

# ==========================================
# UDP Packet Types (Byte 2)
# ==========================================
PACKET_TYPE_HEARTBEAT = 0x01   # NAT keepalive / ping datagram
PACKET_TYPE_MEDIA = 0x02       # Encrypted audio/video payload
PACKET_TYPE_REGISTER = 0x03    # Media endpoint registration for NAT discovery
PACKET_TYPE_ACK = 0x04         # Optional latency measurement acknowledgement

# ==========================================
# Media Stream Types (Byte 3)
# ==========================================
STREAM_TYPE_CONTROL = 0x00
STREAM_TYPE_AUDIO = 0x01
STREAM_TYPE_VIDEO = 0x02
STREAM_TYPE_SCREEN = 0x03

# ==========================================
# Binary Header Struct Specifications
# ==========================================
# Header Struct format: '!BBBBIIIIIHH12s'
# Total Header Length = 40 bytes
# 1.  Magic (1B): B
# 2.  Version (1B): B
# 3.  Packet Type (1B): B
# 4.  Stream Type (1B): B
# 5.  Room ID (4B): I (uint32)
# 6.  Sender ID (4B): I (uint32)
# 7.  Sequence Number (4B): I (uint32)
# 8.  Timestamp ms (4B): I (uint32)
# 9.  Frame ID (4B): I (uint32)
# 10. Fragment Index (2B): H (uint16)
# 11. Total Fragments (2B): H (uint16)
# 12. Nonce (12B): 12s (byte string)
UDP_HEADER_FORMAT = "!BBBBIIIIIHH12s"
UDP_HEADER_SIZE = 40

# AES-256-GCM Parameters
AES_GCM_NONCE_SIZE = 12       # 96-bit initialization vector
AES_GCM_TAG_SIZE = 16         # 128-bit authentication tag
AES_KEY_SIZE = 32             # 256-bit symmetric key

# Datagram Size Limits (Application-level MTU compliance)
# 1200 - 40 (header) - 16 (tag) = 1144 bytes maximum plaintext payload per fragment
MAX_DATAGRAM_SIZE = 1200
MAX_MEDIA_PAYLOAD_SIZE = MAX_DATAGRAM_SIZE - UDP_HEADER_SIZE - AES_GCM_TAG_SIZE  # 1144

# TCP Framing Parameters
TCP_LENGTH_PREFIX_FORMAT = "!I"  # 4-byte big-endian unsigned integer
TCP_LENGTH_PREFIX_SIZE = 4
MAX_TCP_MESSAGE_SIZE = 10 * 1024 * 1024  # 10 MB sanity ceiling

# Meeting Room Constraints
MAX_ROOM_PARTICIPANTS = 4

# Anti-Replay Sliding Window Size (Datagram sequence window)
REPLAY_WINDOW_SIZE = 64
