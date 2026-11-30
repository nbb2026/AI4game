"""Minimal MPQ (v1, Warcraft III) reader: hash/block tables, encrypted files, zlib/bzip2 sectors.
Usage: python mpqread.py ARCHIVE.mpq "Scripts\\common.ai" [out_file]"""
import bz2
import struct
import sys
import zlib

_CRYPT = []


def _init():
    seed = 0x00100001
    table = [0] * 0x500
    for i in range(0x100):
        idx = i
        for _ in range(5):
            seed = (seed * 125 + 3) % 0x2AAAAB
            t1 = (seed & 0xFFFF) << 16
            seed = (seed * 125 + 3) % 0x2AAAAB
            t2 = seed & 0xFFFF
            table[idx] = t1 | t2
            idx += 0x100
    _CRYPT.extend(table)


def hash_string(s, kind):
    s1, s2 = 0x7FED7FED, 0xEEEEEEEE
    for ch in s.upper().replace("/", "\\"):
        c = ord(ch)
        s1 = (_CRYPT[(kind << 8) + c] ^ (s1 + s2)) & 0xFFFFFFFF
        s2 = (c + s1 + s2 + (s2 << 5) + 3) & 0xFFFFFFFF
    return s1


def decrypt(data, key):
    seed = 0xEEEEEEEE
    out = bytearray()
    for i in range(len(data) // 4):
        seed = (seed + _CRYPT[0x400 + (key & 0xFF)]) & 0xFFFFFFFF
        v = struct.unpack_from("<I", data, i * 4)[0]
        v = (v ^ (key + seed)) & 0xFFFFFFFF
        key = (((~key << 0x15) + 0x11111111) | (key >> 0x0B)) & 0xFFFFFFFF
        seed = (v + seed + (seed << 5) + 3) & 0xFFFFFFFF
        out += struct.pack("<I", v)
    return bytes(out) + data[len(data) // 4 * 4:]


class MPQ:
    def __init__(self, path):
        self.f = open(path, "rb")
        data = self.f.read()
        self.data = data
        off = 0
        while True:                                   # the header sits on a 512-byte boundary
            if data[off:off + 4] == b"MPQ\x1a":
                break
            off += 0x200
        self.base = off
        (_, hsize, _, fmt, sshift, htpos, btpos, hcount, bcount) = struct.unpack_from("<4sIIHHIIII", data, off)
        self.sector = 512 << sshift
        ht = decrypt(data[off + htpos: off + htpos + hcount * 16], hash_string("(hash table)", 3))
        bt = decrypt(data[off + btpos: off + btpos + bcount * 16], hash_string("(block table)", 3))
        self.hashes = [struct.unpack_from("<IIHHI", ht, i * 16) for i in range(hcount)]
        self.blocks = [struct.unpack_from("<IIII", bt, i * 16) for i in range(bcount)]

    def find(self, name):
        n = len(self.hashes)
        i = hash_string(name, 0) % n
        a, b = hash_string(name, 1), hash_string(name, 2)
        for _ in range(n):
            h = self.hashes[i]
            if h[4] == 0xFFFFFFFF:
                return None
            if h[0] == a and h[1] == b:
                return self.blocks[h[4]]
            i = (i + 1) % n
        return None

    def read(self, name):
        blk = self.find(name)
        if blk is None:
            return None
        pos, csize, fsize, flags = blk
        raw = self.data[self.base + pos: self.base + pos + csize]
        key = None
        if flags & 0x00010000:                       # encrypted
            key = hash_string(name.split("\\")[-1], 3)
            if flags & 0x00020000:                   # key adjusted by position
                key = ((key + pos) ^ fsize) & 0xFFFFFFFF
        if flags & 0x01000000:                       # single unit
            if key is not None:
                raw = decrypt(raw, key)
            return self._decomp(raw, fsize) if flags & 0x200 else raw
        nsec = (fsize + self.sector - 1) // self.sector
        offs_raw = raw[:(nsec + 1) * 4]
        if key is not None:
            offs_raw = decrypt(offs_raw, key - 1)
        offs = struct.unpack_from("<%dI" % (nsec + 1), offs_raw)
        out = bytearray()
        for i in range(nsec):
            chunk = raw[offs[i]:offs[i + 1]]
            if key is not None:
                chunk = decrypt(chunk, key + i)
            want = min(self.sector, fsize - i * self.sector)
            if flags & 0x200 and len(chunk) < want:
                chunk = self._decomp(chunk, want)
            elif flags & 0x100 and len(chunk) < want:
                raise ValueError("PKWARE implode not supported")
            out += chunk
        return bytes(out)

    @staticmethod
    def _decomp(chunk, want):
        if len(chunk) >= want:
            return chunk
        kind, body = chunk[0], chunk[1:]
        if kind & 0x10:                               # bzip2 (may be followed by zlib)
            body = bz2.decompress(body)
            kind &= ~0x10
        if kind & 0x02:
            body = zlib.decompress(body)
        return body


_init()

if __name__ == "__main__":
    m = MPQ(sys.argv[1])
    d = m.read(sys.argv[2])
    if d is None:
        print("not found")
        sys.exit(1)
    if len(sys.argv) > 3:
        open(sys.argv[3], "wb").write(d)
        print(f"wrote {len(d)} bytes")
    else:
        sys.stdout.buffer.write(d)
