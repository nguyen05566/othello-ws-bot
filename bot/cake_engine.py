#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cake_engine.py — wrapper Cake engine cho GameVH checkers (American 8x8).

Chuyển đổi tọa độ:
  GameVH: sid 0..31, hàng j=0..7 (0 = phía trắng ở trên), cột i=0..3.
          col = 2*i + (j & 1), row = j.  Ô tối: (row+col) chẵn (hàng chẵn: col chẵn).
  Cake:   bitboard 32 ô, PDN 1..32. Đen ở PDN 1-12 (gần đen), trắng ở 21-32.
          Cake bit b (0..31) <-> PDN qua SquareToBit/bit_to_pdn (cake_misc.c).

Quy ước bàn: GameVH hàng 0 = phía trắng (trắng đi xuống, tăng j),
             hàng 7 = phía đen (đen đi lên, giảm j).
PDN (chuẩn Mỹ, nhìn từ phía đen ở dưới):
  hàng gần đen nhất (j=7): PDN 1,2,3,4 (trái->phải theo góc nhìn đen = col tăng)
  hàng gần trắng nhất (j=0): PDN 29,30,31,32
=> PDN = (7-j)*4 + k + 1, trong đó k = thứ tự ô tối trong hàng theo col tăng dần.
   Ô tối trong hàng j: các col c với (j+c) lẻ, xếp theo c tăng dần.
"""
import os
import subprocess
import threading

# GameVH cell values (từ checkers_game.js Board.setup):
#   value 0 = trống
#   value 1 = white man, 2 = white king
#   value 3 = black man, 4 = black king
EMPTY, W_MAN, W_KING, B_MAN, B_KING = 0, 1, 2, 3, 4


def gv_to_rc(sid):
    """GameVH sid -> (row j, col)."""
    j, i = divmod(sid, 4)
    col = 2 * i + (j & 1)
    return j, col


def rc_to_gv(row, col):
    """(row, col) -> GameVH sid (chỉ đúng với ô tối)."""
    i = (col - (row & 1)) // 2
    return row * 4 + i


def gv_to_pdn(sid, white_in_bottom=True):
    """GameVH sid -> PDN 1..32 (chuẩn Mỹ, nhìn từ phía đen).

    white_in_bottom=True (bot slot 0, trắng): hàng j=0 gần trắng nhất.
      PDN hàng gần đen nhất (j=7) = 1..4. Trong hàng, PDN tăng theo col
      GIẢM dần trên màn hình (góc nhìn đen đối diện) -> đảo thứ tự cột.
    white_in_bottom=False (bot slot 1, đen): hàng j=0 gần đen nhất.
      PDN hàng gần đen nhất (j=0) = 1..4, tăng theo col tăng dần.
    """
    j, col = gv_to_rc(sid)
    dark_cols = [c for c in range(8) if ((j + c) & 1) == 0]
    k = dark_cols.index(col)
    if white_in_bottom:
        return (7 - j) * 4 + (3 - k) + 1
    return j * 4 + k + 1


def pdn_to_gv(pdn, white_in_bottom=True):
    """PDN 1..32 -> GameVH sid (ngược của gv_to_pdn)."""
    n = pdn - 1
    if white_in_bottom:
        j = 7 - (n // 4)
        k = 3 - (n % 4)
    else:
        j = n // 4
        k = n % 4
    dark_cols = [c for c in range(8) if ((j + c) & 1) == 0]
    col = dark_cols[k]
    return rc_to_gv(j, col)


def board_to_bitboards(cells, white_in_bottom=True):
    """cells: list[32] giá trị GameVH -> (bm, bk, wm, wk) Cake bitboards (int).

    Cake bit index: dùng SquareToBit(pdn) từ cake_misc.c.
    """
    bm = bk = wm = wk = 0
    for sid, v in enumerate(cells):
        if v == EMPTY:
            continue
        pdn = gv_to_pdn(sid, white_in_bottom)
        bit = 1 << pdn_to_bit(pdn)
        if v == B_MAN:
            bm |= bit
        elif v == B_KING:
            bk |= bit
        elif v == W_MAN:
            wm |= bit
        elif v == W_KING:
            wk |= bit
    return bm, bk, wm, wk


def pdn_to_bit(square):
    """SquareToBit từ cake_misc.c: PDN (1..32) -> bit (0..31)."""
    s = square - 1
    x = s % 4
    y = s // 4
    return 4 * y + (3 - x)


def bit_to_pdn(bit):
    """Bảng square[32] từ notation() trong cake_misc.c."""
    table = [4, 3, 2, 1, 8, 7, 6, 5,
             12, 11, 10, 9, 16, 15, 14, 13,
             20, 19, 18, 17, 24, 23, 22, 21,
             28, 27, 26, 25, 32, 31, 30, 29]
    return table[bit & 31]


class CakeEngine:
    """Gọi cake binary (driver) qua subprocess, mỗi nước 1 lần chạy."""

    def __init__(self, binary=None, depth=15, time_ms=2000):
        here = os.path.dirname(os.path.abspath(__file__))
        cands = [binary,
                 os.path.join(here, "cake-engine", "cake"),
                 os.path.join(here, "cake")]
        self.binary = next((p for p in cands if p and os.path.exists(p)), None)
        self.depth = depth
        self.time_ms = time_ms
        self.lock = threading.Lock()
        self.ok = self.binary is not None

    def best_move(self, cells, my_color, white_in_bottom=True):
        """cells: list[32] GameVH values; my_color: 'w'/'b' (hoặc 1/2).
        white_in_bottom: True nếu bot cầm trắng (slot 0) — ảnh hưởng mirror cột.
        Trả (from_sid, to_sid) GameVH hoặc None."""
        if not self.ok:
            return None
        with self.lock:
            bm, bk, wm, wk = board_to_bitboards(cells, white_in_bottom)
            color_c = 'W' if my_color in ('w', 'W', 1) else 'B'
            inp = f"{color_c} {self.depth} {self.time_ms} {bm} {bk} {wm} {wk}\n"
            try:
                r = subprocess.run([self.binary], input=inp, capture_output=True,
                                   text=True, timeout=self.time_ms / 1000.0 + 30)
            except Exception:
                return None
            out = (r.stdout or "").strip()
            # Output: "BEST 11-15" hoặc "BEST 11x18"
            for line in out.splitlines():
                if line.startswith("BEST "):
                    mv = line[5:].strip()
                    if mv == "NONE" or not mv:
                        return None
                    sep = 'x' if 'x' in mv else '-'
                    parts = mv.split(sep)
                    if len(parts) < 2:
                        return None
                    try:
                        from_pdn = int(parts[0])
                        to_pdn = int(parts[-1])
                    except ValueError:
                        return None
                    return (pdn_to_gv(from_pdn, white_in_bottom), pdn_to_gv(to_pdn, white_in_bottom))
            return None


# ---------------- Luật checkers (validate + fallback) ----------------
DIRS_MAN = {"w": [(1, -1), (1, 1)], "b": [(-1, -1), (-1, 1)]}
DIRS_KING = [(-1, -1), (-1, 1), (1, -1), (1, 1)]


def _inside(r, c):
    return 0 <= r < 8 and 0 <= c < 8


def _color_of(v):
    if v in (W_MAN, W_KING):
        return 'w'
    if v in (B_MAN, B_KING):
        return 'b'
    return None


def _dirs(v):
    if v in (W_KING, B_KING):
        return DIRS_KING
    return DIRS_MAN[_color_of(v)]


def legal_moves(cells, color):
    """Sinh mọi nước hợp lệ (kèm đường đi đầy đủ) cho color ('w'/'b').
    Trả list các path [(r,c), ...] — path[0]=xuất phát, path[-1]=đích.
    Luật Mỹ: bắt buộc ăn; ăn nhiều quân được chọn (không bắt buộc tối đa);
    vua bay 1 ô (không bay xa như quốc tế)."""
    captures = []

    def dfs(board, r, c, path):
        extended = False
        v = board[r * 8 + c] if False else None
        return extended

    # Dùng board dạng dict (r,c)->value cho dễ
    B = {}
    for sid, v in enumerate(cells):
        if v:
            B[gv_to_rc(sid)] = v

    def captures_from(board, r, c, v):
        res = []
        for dr, dc in _dirs(v):
            mr, mc = r + dr, c + dc
            lr, lc = r + 2 * dr, c + 2 * dc
            if not _inside(lr, lc):
                continue
            mid = board.get((mr, mc))
            if mid is None or _color_of(mid) == color:
                continue
            if (lr, lc) in board:
                continue
            res.append(((lr, lc), (mr, mc)))
        return res

    def extend(board, r, c, v, path, out):
        caps = captures_from(board, r, c, v)
        if not caps:
            if len(path) > 1:
                out.append(list(path))
            return
        for (lr, lc), (mr, mc) in caps:
            nb = dict(board)
            del nb[(r, c)]
            del nb[(mr, mc)]
            nv = v
            # phong vua khi tới hàng cuối (trắng: r=7? theo quy ước j tăng = đi xuống phía đen)
            # Trắng ở j nhỏ đi xuống (j tăng): tới j=7 phong. Đen ở j lớn đi lên: tới j=0 phong.
            if v == W_MAN and lr == 7:
                nv = W_KING
            elif v == B_MAN and lr == 0:
                nv = B_KING
            nb[(lr, lc)] = nv
            path.append((lr, lc))
            if nv != v:
                out.append(list(path))
            else:
                extend(nb, lr, lc, nv, path, out)
            path.pop()

    for (r, c), v in list(B.items()):
        if _color_of(v) == color:
            extend(B, r, c, v, [(r, c)], captures)

    if captures:
        return captures

    moves = []
    for (r, c), v in B.items():
        if _color_of(v) != color:
            continue
        for dr, dc in _dirs(v):
            nr, nc = r + dr, c + dc
            if _inside(nr, nc) and (nr, nc) not in B:
                moves.append([(r, c), (nr, nc)])
    return moves


def path_to_sids(path):
    return [rc_to_gv(r, c) for (r, c) in path]
