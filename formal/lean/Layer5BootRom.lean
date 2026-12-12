-- SPDX-License-Identifier: Apache-2.0
/-
  formal/lean/Layer5BootRom.lean

  Layer 5 of the 7-Layer Silicon-to-Host Formal Spine:
  Exact 232-word Boot-ROM embedding (`rtl/protocol_boot_rom.v` /
  `firmware/build/boot/boot_rom.hex`, `0x00..0xE7` + `0xF000` HALT default
  for `0xE8..0xFF`), unique `WCTL RUN` handover at `PC = 0xA7`, unverified-SRAM
  fetch isolation (`corePmFetch == false` prior to `WCTL RUN` stall),
  DR 0013 Finding F8 count-complement UART frame guard (`h_comp`),
  DR 0013 Finding F1 zero-signature hazard & rejection (`word255 != 0x0000`),
  and concrete Boot-ROM execution proofs for `h_comp`, `warm_start`, `spi_boot`,
  and `run_image`.

  Zero `sorry`, zero custom axioms, zero external dependencies.
-/

import lean.Layer1Isa
import lean.Layer4Primitives

namespace Layer5BootRom

open Layer1Isa
open Layer4Primitives

/-- Exact 256-entry combinational table of `rtl/protocol_boot_rom.v` (232 shipped
    Boot-ROM words `0x00..0xE7`, with `0xE8..0xFF` defaulting to `0xF000` `HALT`),
    structured as a depth-8 balanced binary search tree for O(1) kernel reduction. -/
def bootRomWord (addr : BitVec 8) : BitVec 16 :=
  let a := addr.toNat
  if a < 128 then
    if a < 64 then
      if a < 32 then
        if a < 16 then
          if a < 8 then
            if a < 4 then
              if a < 2 then
                if a < 1 then
                  0x9000#16 -- 0x00
                else
                  0x1460#16 -- 0x01
              else
                if a < 3 then
                  0x5100#16 -- 0x02
                else
                  0x1440#16 -- 0x03
            else
              if a < 6 then
                if a < 5 then
                  0x4400#16 -- 0x04
                else
                  0xD093#16 -- 0x05
              else
                if a < 7 then
                  0x1420#16 -- 0x06
                else
                  0x4400#16 -- 0x07
          else
            if a < 12 then
              if a < 10 then
                if a < 9 then
                  0xD0A8#16 -- 0x08
                else
                  0x10FF#16 -- 0x09
              else
                if a < 11 then
                  0xA300#16 -- 0x0A
                else
                  0xA001#16 -- 0x0B
            else
              if a < 14 then
                if a < 13 then
                  0x1001#16 -- 0x0C
                else
                  0xA200#16 -- 0x0D
              else
                if a < 15 then
                  0x1C00#16 -- 0x0E
                else
                  0x1402#16 -- 0x0F
        else
          if a < 24 then
            if a < 20 then
              if a < 18 then
                if a < 17 then
                  0x9800#16 -- 0x10
                else
                  0x5900#16 -- 0x11
              else
                if a < 19 then
                  0xE010#16 -- 0x12
                else
                  0x1480#16 -- 0x13
            else
              if a < 22 then
                if a < 21 then
                  0xB0FF#16 -- 0x14
                else
                  0xB0FF#16 -- 0x15
              else
                if a < 23 then
                  0xB085#16 -- 0x16
                else
                  0x9800#16 -- 0x17
          else
            if a < 28 then
              if a < 26 then
                if a < 25 then
                  0x8800#16 -- 0x18
                else
                  0x8900#16 -- 0x19
              else
                if a < 27 then
                  0x8900#16 -- 0x1A
                else
                  0x8900#16 -- 0x1B
            else
              if a < 30 then
                if a < 29 then
                  0x8900#16 -- 0x1C
                else
                  0x8900#16 -- 0x1D
              else
                if a < 31 then
                  0x8900#16 -- 0x1E
                else
                  0x8900#16 -- 0x1F
      else
        if a < 48 then
          if a < 40 then
            if a < 36 then
              if a < 34 then
                if a < 33 then
                  0x8000#16 -- 0x20
                else
                  0x6200#16 -- 0x21
              else
                if a < 35 then
                  0x8400#16 -- 0x22
                else
                  0x6500#16 -- 0x23
            else
              if a < 38 then
                if a < 37 then
                  0xB0FF#16 -- 0x24
                else
                  0xB0A3#16 -- 0x25
              else
                if a < 39 then
                  0xE017#16 -- 0x26
                else
                  0x6F00#16 -- 0x27
          else
            if a < 44 then
              if a < 42 then
                if a < 41 then
                  0xD074#16 -- 0x28
                else
                  0x1401#16 -- 0x29
              else
                if a < 43 then
                  0x4D00#16 -- 0x2A
                else
                  0xD079#16 -- 0x2B
            else
              if a < 46 then
                if a < 45 then
                  0x4D00#16 -- 0x2C
                else
                  0xD086#16 -- 0x2D
              else
                if a < 47 then
                  0x4D00#16 -- 0x2E
                else
                  0xD089#16 -- 0x2F
        else
          if a < 56 then
            if a < 52 then
              if a < 50 then
                if a < 49 then
                  0x4D00#16 -- 0x30
                else
                  0xD039#16 -- 0x31
              else
                if a < 51 then
                  0x4D00#16 -- 0x32
                else
                  0xD07F#16 -- 0x33
            else
              if a < 54 then
                if a < 53 then
                  0x9607#16 -- 0x34
                else
                  0x7100#16 -- 0x35
              else
                if a < 55 then
                  0xA000#16 -- 0x36
                else
                  0x1C04#16 -- 0x37
          else
            if a < 60 then
              if a < 58 then
                if a < 57 then
                  0xC00F#16 -- 0x38
                else
                  0x9606#16 -- 0x39
              else
                if a < 59 then
                  0x7100#16 -- 0x3A
                else
                  0x9600#16 -- 0x3B
            else
              if a < 62 then
                if a < 61 then
                  0x6100#16 -- 0x3C
                else
                  0x1015#16 -- 0x3D
              else
                if a < 63 then
                  0xE040#16 -- 0x3E
                else
                  0x1006#16 -- 0x3F
    else
      if a < 96 then
        if a < 80 then
          if a < 72 then
            if a < 68 then
              if a < 66 then
                if a < 65 then
                  0xA000#16 -- 0x40
                else
                  0x1400#16 -- 0x41
              else
                if a < 67 then
                  0xA402#16 -- 0x42
                else
                  0x1801#16 -- 0x43
            else
              if a < 70 then
                if a < 69 then
                  0x1C00#16 -- 0x44
                else
                  0xAE00#16 -- 0x45
              else
                if a < 71 then
                  0x1480#16 -- 0x46
                else
                  0xB0FF#16 -- 0x47
          else
            if a < 76 then
              if a < 74 then
                if a < 73 then
                  0xB0AD#16 -- 0x48
                else
                  0x2C00#16 -- 0x49
              else
                if a < 75 then
                  0x5E00#16 -- 0x4A
                else
                  0xAE00#16 -- 0x4B
            else
              if a < 78 then
                if a < 77 then
                  0x8000#16 -- 0x4C
                else
                  0x8400#16 -- 0x4D
              else
                if a < 79 then
                  0x6500#16 -- 0x4E
                else
                  0xB0FF#16 -- 0x4F
        else
          if a < 88 then
            if a < 84 then
              if a < 82 then
                if a < 81 then
                  0xB0AA#16 -- 0x50
                else
                  0xE049#16 -- 0x51
              else
                if a < 83 then
                  0xB001#16 -- 0x52
                else
                  0xAA00#16 -- 0x53
            else
              if a < 86 then
                if a < 85 then
                  0xB0FF#16 -- 0x54
                else
                  0xB0AA#16 -- 0x55
              else
                if a < 87 then
                  0x9602#16 -- 0x56
                else
                  0x6500#16 -- 0x57
          else
            if a < 92 then
              if a < 90 then
                if a < 89 then
                  0xE05D#16 -- 0x58
                else
                  0x9207#16 -- 0x59
              else
                if a < 91 then
                  0x1401#16 -- 0x5A
                else
                  0xA402#16 -- 0x5B
            else
              if a < 94 then
                if a < 93 then
                  0xC043#16 -- 0x5C
                else
                  0x1801#16 -- 0x5D
              else
                if a < 95 then
                  0x4600#16 -- 0x5E
                else
                  0xE064#16 -- 0x5F
      else
        if a < 112 then
          if a < 104 then
            if a < 100 then
              if a < 98 then
                if a < 97 then
                  0x9206#16 -- 0x60
                else
                  0x1402#16 -- 0x61
              else
                if a < 99 then
                  0xA402#16 -- 0x62
                else
                  0xC043#16 -- 0x63
            else
              if a < 102 then
                if a < 101 then
                  0x9200#16 -- 0x64
                else
                  0x1406#16 -- 0x65
              else
                if a < 103 then
                  0x7100#16 -- 0x66
                else
                  0xE072#16 -- 0x67
          else
            if a < 108 then
              if a < 106 then
                if a < 105 then
                  0x1000#16 -- 0x68
                else
                  0xA200#16 -- 0x69
              else
                if a < 107 then
                  0xA000#16 -- 0x6A
                else
                  0xA001#16 -- 0x6B
            else
              if a < 110 then
                if a < 109 then
                  0xA300#16 -- 0x6C
                else
                  0xA002#16 -- 0x6D
              else
                if a < 111 then
                  0x2400#16 -- 0x6E
                else
                  0x2800#16 -- 0x6F
        else
          if a < 120 then
            if a < 116 then
              if a < 114 then
                if a < 113 then
                  0x1C01#16 -- 0x70
                else
                  0xC0A4#16 -- 0x71
              else
                if a < 115 then
                  0x1C00#16 -- 0x72
                else
                  0xC00F#16 -- 0x73
            else
              if a < 118 then
                if a < 117 then
                  0x14A5#16 -- 0x74
                else
                  0x7400#16 -- 0x75
              else
                if a < 119 then
                  0xE00F#16 -- 0x76
                else
                  0x1C01#16 -- 0x77
          else
            if a < 124 then
              if a < 122 then
                if a < 121 then
                  0xC00F#16 -- 0x78
                else
                  0xA000#16 -- 0x79
              else
                if a < 123 then
                  0x1400#16 -- 0x7A
                else
                  0xA402#16 -- 0x7B
            else
              if a < 126 then
                if a < 125 then
                  0xA406#16 -- 0x7C
                else
                  0x1C05#16 -- 0x7D
              else
                if a < 127 then
                  0xC00F#16 -- 0x7E
                else
                  0x9A00#16 -- 0x7F
  else
    if a < 192 then
      if a < 160 then
        if a < 144 then
          if a < 136 then
            if a < 132 then
              if a < 130 then
                if a < 129 then
                  0x7200#16 -- 0x80
                else
                  0x3100#16 -- 0x81
              else
                if a < 131 then
                  0x1015#16 -- 0x82
                else
                  0xE040#16 -- 0x83
            else
              if a < 134 then
                if a < 133 then
                  0x1C02#16 -- 0x84
                else
                  0xC00F#16 -- 0x85
              else
                if a < 135 then
                  0xA003#16 -- 0x86
                else
                  0x1C03#16 -- 0x87
          else
            if a < 140 then
              if a < 138 then
                if a < 137 then
                  0xC00F#16 -- 0x88
                else
                  0xA004#16 -- 0x89
              else
                if a < 139 then
                  0x9600#16 -- 0x8A
                else
                  0x6500#16 -- 0x8B
            else
              if a < 142 then
                if a < 141 then
                  0x1C06#16 -- 0x8C
                else
                  0xD00F#16 -- 0x8D
              else
                if a < 143 then
                  0x1801#16 -- 0x8E
                else
                  0x4600#16 -- 0x8F
        else
          if a < 152 then
            if a < 148 then
              if a < 146 then
                if a < 145 then
                  0xA400#16 -- 0x90
                else
                  0x1C02#16 -- 0x91
              else
                if a < 147 then
                  0xC00F#16 -- 0x92
                else
                  0x1800#16 -- 0x93
            else
              if a < 150 then
                if a < 149 then
                  0x1C01#16 -- 0x94
                else
                  0xA802#16 -- 0x95
              else
                if a < 151 then
                  0xA806#16 -- 0x96
                else
                  0x9203#16 -- 0x97
          else
            if a < 156 then
              if a < 154 then
                if a < 153 then
                  0x9604#16 -- 0x98
                else
                  0xA802#16 -- 0x99
              else
                if a < 155 then
                  0xA003#16 -- 0x9A
                else
                  0xA404#16 -- 0x9B
            else
              if a < 158 then
                if a < 157 then
                  0x3B00#16 -- 0x9C
                else
                  0xE097#16 -- 0x9D
              else
                if a < 159 then
                  0x6100#16 -- 0x9E
                else
                  0xD009#16 -- 0x9F
      else
        if a < 176 then
          if a < 168 then
            if a < 164 then
              if a < 162 then
                if a < 161 then
                  0x9207#16 -- 0xA0
                else
                  0x9606#16 -- 0xA1
              else
                if a < 163 then
                  0x6100#16 -- 0xA2
                else
                  0xE009#16 -- 0xA3
            else
              if a < 166 then
                if a < 165 then
                  0x6F00#16 -- 0xA4
                else
                  0x1C00#16 -- 0xA5
              else
                if a < 167 then
                  0x8C00#16 -- 0xA6
                else
                  0xA805#16 -- 0xA7
          else
            if a < 172 then
              if a < 170 then
                if a < 169 then
                  0x1801#16 -- 0xA8
                else
                  0xAB00#16 -- 0xA9
              else
                if a < 171 then
                  0x180B#16 -- 0xAA
                else
                  0xA800#16 -- 0xAB
            else
              if a < 174 then
                if a < 173 then
                  0x1C04#16 -- 0xAC
                else
                  0x1808#16 -- 0xAD
              else
                if a < 175 then
                  0x1006#16 -- 0xAE
                else
                  0xAF00#16 -- 0xAF
        else
          if a < 184 then
            if a < 180 then
              if a < 178 then
                if a < 177 then
                  0x1418#16 -- 0xB0
                else
                  0xAB00#16 -- 0xB1
              else
                if a < 179 then
                  0xAF00#16 -- 0xB2
                else
                  0x4700#16 -- 0xB3
            else
              if a < 182 then
                if a < 181 then
                  0xE0B1#16 -- 0xB4
                else
                  0x140E#16 -- 0xB5
              else
                if a < 183 then
                  0xA300#16 -- 0xB6
                else
                  0xA700#16 -- 0xB7
          else
            if a < 188 then
              if a < 186 then
                if a < 185 then
                  0xA300#16 -- 0xB8
                else
                  0xA700#16 -- 0xB9
              else
                if a < 187 then
                  0xAF00#16 -- 0xBA
                else
                  0x1460#16 -- 0xBB
            else
              if a < 190 then
                if a < 189 then
                  0xAB00#16 -- 0xBC
                else
                  0xAF00#16 -- 0xBD
              else
                if a < 191 then
                  0x4700#16 -- 0xBE
                else
                  0xE0BC#16 -- 0xBF
    else
      if a < 224 then
        if a < 208 then
          if a < 200 then
            if a < 196 then
              if a < 194 then
                if a < 193 then
                  0x1440#16 -- 0xC0
                else
                  0x1808#16 -- 0xC1
              else
                if a < 195 then
                  0xAB00#16 -- 0xC2
                else
                  0x9900#16 -- 0xC3
            else
              if a < 198 then
                if a < 197 then
                  0xAF00#16 -- 0xC4
                else
                  0x5B00#16 -- 0xC5
              else
                if a < 199 then
                  0x8800#16 -- 0xC6
                else
                  0x8800#16 -- 0xC7
          else
            if a < 204 then
              if a < 202 then
                if a < 201 then
                  0x8100#16 -- 0xC8
                else
                  0x6200#16 -- 0xC9
              else
                if a < 203 then
                  0x4700#16 -- 0xCA
                else
                  0xD0D1#16 -- 0xCB
            else
              if a < 206 then
                if a < 205 then
                  0x1820#16 -- 0xCC
                else
                  0x7900#16 -- 0xCD
              else
                if a < 207 then
                  0xE0C1#16 -- 0xCE
                else
                  0xA003#16 -- 0xCF
        else
          if a < 216 then
            if a < 212 then
              if a < 210 then
                if a < 209 then
                  0xC0C1#16 -- 0xD0
                else
                  0xA004#16 -- 0xD1
              else
                if a < 211 then
                  0x9A02#16 -- 0xD2
                else
                  0x6A00#16 -- 0xD3
            else
              if a < 214 then
                if a < 213 then
                  0xE0C0#16 -- 0xD4
                else
                  0x1805#16 -- 0xD5
              else
                if a < 215 then
                  0xAB00#16 -- 0xD6
                else
                  0x1000#16 -- 0xD7
          else
            if a < 220 then
              if a < 218 then
                if a < 217 then
                  0xA000#16 -- 0xD8
                else
                  0xA300#16 -- 0xD9
              else
                if a < 219 then
                  0x9207#16 -- 0xDA
                else
                  0x9606#16 -- 0xDB
            else
              if a < 222 then
                if a < 221 then
                  0x6100#16 -- 0xDC
                else
                  0xE0E7#16 -- 0xDD
              else
                if a < 223 then
                  0x18FF#16 -- 0xDE
                else
                  0xA802#16 -- 0xDF
      else
        if a < 240 then
          if a < 232 then
            if a < 228 then
              if a < 226 then
                if a < 225 then
                  0x9A03#16 -- 0xE0
                else
                  0x9204#16 -- 0xE1
              else
                if a < 227 then
                  0x6200#16 -- 0xE2
                else
                  0xD0E7#16 -- 0xE3
            else
              if a < 230 then
                if a < 229 then
                  0x1000#16 -- 0xE4
                else
                  0x1800#16 -- 0xE5
              else
                if a < 231 then
                  0xC0A4#16 -- 0xE6
                else
                  0xF000#16 -- 0xE7
          else
            if a < 236 then
              if a < 234 then
                if a < 233 then
                  0xF000#16 -- 0xE8
                else
                  0xF000#16 -- 0xE9
              else
                if a < 235 then
                  0xF000#16 -- 0xEA
                else
                  0xF000#16 -- 0xEB
            else
              if a < 238 then
                if a < 237 then
                  0xF000#16 -- 0xEC
                else
                  0xF000#16 -- 0xED
              else
                if a < 239 then
                  0xF000#16 -- 0xEE
                else
                  0xF000#16 -- 0xEF
        else
          if a < 248 then
            if a < 244 then
              if a < 242 then
                if a < 241 then
                  0xF000#16 -- 0xF0
                else
                  0xF000#16 -- 0xF1
              else
                if a < 243 then
                  0xF000#16 -- 0xF2
                else
                  0xF000#16 -- 0xF3
            else
              if a < 246 then
                if a < 245 then
                  0xF000#16 -- 0xF4
                else
                  0xF000#16 -- 0xF5
              else
                if a < 247 then
                  0xF000#16 -- 0xF6
                else
                  0xF000#16 -- 0xF7
          else
            if a < 252 then
              if a < 250 then
                if a < 249 then
                  0xF000#16 -- 0xF8
                else
                  0xF000#16 -- 0xF9
              else
                if a < 251 then
                  0xF000#16 -- 0xFA
                else
                  0xF000#16 -- 0xFB
            else
              if a < 254 then
                if a < 253 then
                  0xF000#16 -- 0xFC
                else
                  0xF000#16 -- 0xFD
              else
                if a < 255 then
                  0xF000#16 -- 0xFE
                else
                  0xF000#16 -- 0xFF

/-- Predicate recognizing any `WCTL RUN` encoding (`opcode = OUT, rs = 00, imm8 = 0x05`, any `rd`). -/
def isWctlRunWord (w : BitVec 16) : Bool :=
  let d := decodeWord w
  (d.opcode == OP_OUT) && (d.rs == PORT_UI_IN) && (d.imm8 == CTL_RUN)

/-- Depth-16 `16 x 16` exhaustive check over all 256 `BitVec 8` values (avoids 256-deep recursion). -/
private theorem all_fin256_check (p : BitVec 8 → Bool)
    (hall : (List.range 16).all (fun hi =>
      (List.range 16).all (fun lo => p (BitVec.ofNat 8 (16 * hi + lo)))) = true) :
    ∀ addr : BitVec 8, p addr = true := by
  intro addr
  have hlt : addr.toNat < 256 := addr.isLt
  let hi := addr.toNat / 16
  let lo := addr.toNat % 16
  have hhi : hi ∈ List.range 16 := List.mem_range.mpr (by omega)
  have hlo : lo ∈ List.range 16 := List.mem_range.mpr (by omega)
  have h1 := List.all_eq_true.mp hall hi hhi
  have h2 := List.all_eq_true.mp h1 lo hlo
  have hdecomp : 16 * hi + lo = addr.toNat := by omega
  have heq : BitVec.ofNat 8 (16 * hi + lo) = addr := by
    apply BitVec.eq_of_toNat_eq
    rw [hdecomp, BitVec.toNat_ofNat, Nat.mod_eq_of_lt hlt]
  simpa [heq] using h2

private theorem word16_bytes_or_eq_zero (w : BitVec 16) :
    (((w.extractLsb' 8 8) ||| (w.extractLsb' 0 8)) == 0#8) = (w == 0x0000#16) ∧
    (((w.extractLsb' 0 8) ||| (w.extractLsb' 8 8)) == 0#8) = (w == 0x0000#16) := by
  have h1 : (((w.extractLsb' 8 8) ||| (w.extractLsb' 0 8)) == 0#8) = (w == 0x0000#16) := by
    by_cases hw : w = 0x0000#16
    · subst hw; rfl
    · rw [beq_false_of_ne hw]
      apply Bool.eq_false_iff.mpr
      intro heq
      apply hw
      have hor : (w.extractLsb' 8 8) ||| (w.extractLsb' 0 8) = 0#8 := eq_of_beq heq
      apply BitVec.eq_of_getLsbD_eq
      intro i hi
      by_cases h8 : i < 8
      · have hb : ((w.extractLsb' 8 8 ||| w.extractLsb' 0 8).getLsbD i) = false := by
          rw [hor]; simp
        simp only [BitVec.getLsbD_or, BitVec.getLsbD_extractLsb', h8, decide_true,
          Nat.zero_add, Bool.true_and, Bool.or_eq_false_iff] at hb
        simpa using hb.2
      · have hi8 : i - 8 < 8 := by omega
        have hb : ((w.extractLsb' 8 8 ||| w.extractLsb' 0 8).getLsbD (i - 8)) = false := by
          rw [hor]; simp
        have heq_i : 8 + (i - 8) = i := by omega
        simp only [BitVec.getLsbD_or, BitVec.getLsbD_extractLsb', hi8, decide_true,
          heq_i, Bool.true_and, Bool.or_eq_false_iff] at hb
        simpa using hb.1
  have hcomm : (w.extractLsb' 0 8) ||| (w.extractLsb' 8 8) =
               (w.extractLsb' 8 8) ||| (w.extractLsb' 0 8) := by
    apply BitVec.eq_of_getLsbD_eq; intro i _; simp [Bool.or_comm]
  exact ⟨h1, by rw [hcomm, h1]⟩

/-- L5.1: Across all 256 Boot-ROM addresses `0x00..0xFF`, `WCTL RUN` occurs at the
    UNIQUE address `0xA7` (`PC = 167`, the tail of `run_image`). -/
theorem bootRom_unique_wctl_run_at_0xA7 (addr : BitVec 8) :
    isWctlRunWord (bootRomWord addr) = true ↔ addr = 0xA7#8 := by
  have hcheck : ∀ a : BitVec 8, (isWctlRunWord (bootRomWord a) == (a == 0xA7#8)) = true :=
    all_fin256_check _ rfl
  have ha := eq_of_beq (hcheck addr)
  rw [ha]
  exact beq_iff_eq

/-- L5.2: Every out-of-image Boot-ROM address (`addr >= 232`, i.e., `0xE8..0xFF`, plus
    `spi_fail` at `0xE7` = `231`) decodes identically to `0xF000` (`HALT`). -/
theorem bootRom_outside_image_and_spi_fail_halt (addr : BitVec 8)
    (hge : 231 ≤ addr.toNat) :
    bootRomWord addr = 0xF000#16 := by
  have hcheck : ∀ a : BitVec 8, (!(decide (231 ≤ a.toNat)) || (bootRomWord a == 0xF000#16)) = true :=
    all_fin256_check _ rfl
  have ha := hcheck addr
  have hdec : decide (231 ≤ addr.toNat) = true := decide_eq_true hge
  rw [hdec] at ha
  exact eq_of_beq ha

/-- L5.3: Unverified SRAM is NEVER fetched while executing from the Boot ROM —
    whenever `coreFetchRom s sl = true`, `corePmFetch s sl` (`u_prog_mem.fetch_en`) is
    `false` on every cycle except the single stall cycle of `WCTL RUN` (`ctl_stall && stall_run`). -/
theorem bootRom_unverified_sram_never_fetched (s : CoreState) (sl : Bool)
    (hrom : coreFetchRom s sl = true) :
    corePmFetch s sl = (s.ctl_stall && s.stall_run) := by
  unfold corePmFetch
  rw [hrom]
  rfl

/-- L5.4: DR 0013 Finding F8 algebraic closure — for ALL 8-bit `count` and `comp`,
    the Boot ROM's `((comp ^ count) + 1 == 0)` test holds if and only if `comp == ~count`
    (no corrupted count/complement pair can pass unless both bytes were identically inverted). -/
theorem bootRom_f8_complement_check_iff (count comp : BitVec 8) :
    ((comp ^^^ count) + 1#8 == 0#8) = true ↔ comp = ~~~count := by
  have hplus1 : ∀ x : BitVec 8, ((x + 1#8 == 0#8) == (x == 0xFF#8)) = true :=
    all_fin256_check _ rfl
  have hx := eq_of_beq (hplus1 (comp ^^^ count))
  rw [hx, beq_iff_eq]
  have hff_bit : ∀ i : Nat, i < 8 → (0xFF#8).getLsbD i = true := by
    intro i hi
    have hb : i = 0 ∨ i = 1 ∨ i = 2 ∨ i = 3 ∨ i = 4 ∨ i = 5 ∨ i = 6 ∨ i = 7 := by omega
    rcases hb with rfl|rfl|rfl|rfl|rfl|rfl|rfl|rfl <;> rfl
  constructor
  · intro h
    apply BitVec.eq_of_getLsbD_eq
    intro i hi
    have hb : (comp ^^^ count).getLsbD i = true := by rw [h]; exact hff_bit i hi
    simp only [BitVec.getLsbD_xor] at hb
    simp only [BitVec.getLsbD_not, hi, decide_true, Bool.true_and]
    cases hc1 : comp.getLsbD i <;> cases hc2 : count.getLsbD i <;> simp [hc1, hc2] at hb ⊢
  · rintro rfl
    apply BitVec.eq_of_getLsbD_eq
    intro i hi
    simp only [BitVec.getLsbD_xor, BitVec.getLsbD_not, hi, decide_true, Bool.true_and, hff_bit i hi]
    cases (count.getLsbD i) <;> rfl

/-- Single synchronous Boot-ROM + `protocol_core` execution step (`serial_loaded = false`,
    `rom_word = bootRomWord s.pc`). -/
def bootRomStep (s : CoreState) (sram_word : BitVec 16) (pm_crc : BitVec 16) : CoreState :=
  coreStep s
    { rst_n := true, run_phase := true, instr_word := sram_word, rom_word := bootRomWord s.pc,
      port_ui_in := 0#8, port_uio_in := 0#8, pm_crc := pm_crc, serial_loaded := false }

/-- Helper checking whether `corePmWe` asserts on a Boot-ROM step. -/
def bootRomPmWe (s : CoreState) (sram_word : BitVec 16) (pm_crc : BitVec 16) : Bool :=
  corePmWe s
    { rst_n := true, run_phase := true, instr_word := sram_word, rom_word := bootRomWord s.pc,
      port_ui_in := 0#8, port_uio_in := 0#8, pm_crc := pm_crc, serial_loaded := false }

private theorem rom_7F : bootRomWord 0x7F#8 = 0x9A00#16 := rfl
private theorem rom_80 : bootRomWord 0x80#8 = 0x7200#16 := rfl
private theorem rom_81 : bootRomWord 0x81#8 = 0x3100#16 := rfl
private theorem rom_82 : bootRomWord 0x82#8 = 0x1015#16 := rfl
private theorem rom_83 : bootRomWord 0x83#8 = 0xE040#16 := rfl
private theorem rom_84 : bootRomWord 0x84#8 = 0x1C02#16 := rfl
private theorem rom_85 : bootRomWord 0x85#8 = 0xC00F#16 := rfl
private theorem rom_9E : bootRomWord 0x9E#8 = 0x6100#16 := rfl
private theorem rom_9F : bootRomWord 0x9F#8 = 0xD009#16 := rfl
private theorem rom_A0 : bootRomWord 0xA0#8 = 0x9207#16 := rfl
private theorem rom_A1 : bootRomWord 0xA1#8 = 0x9606#16 := rfl
private theorem rom_A2 : bootRomWord 0xA2#8 = 0x6100#16 := rfl
private theorem rom_A3 : bootRomWord 0xA3#8 = 0xE009#16 := rfl
private theorem rom_A4 : bootRomWord 0xA4#8 = 0x6F00#16 := rfl
private theorem rom_A5 : bootRomWord 0xA5#8 = 0x1C00#16 := rfl
private theorem rom_A6 : bootRomWord 0xA6#8 = 0x8C00#16 := rfl
private theorem rom_A7 : bootRomWord 0xA7#8 = 0xA805#16 := rfl
private theorem rom_DA : bootRomWord 0xDA#8 = 0x9207#16 := rfl
private theorem rom_DB : bootRomWord 0xDB#8 = 0x9606#16 := rfl
private theorem rom_DC : bootRomWord 0xDC#8 = 0x6100#16 := rfl
private theorem rom_DD : bootRomWord 0xDD#8 = 0xE0E7#16 := rfl
private theorem rom_DE : bootRomWord 0xDE#8 = 0x18FF#16 := rfl
private theorem rom_DF : bootRomWord 0xDF#8 = 0xA802#16 := rfl
private theorem rom_E0 : bootRomWord 0xE0#8 = 0x9A03#16 := rfl
private theorem rom_E1 : bootRomWord 0xE1#8 = 0x9204#16 := rfl
private theorem rom_E2 : bootRomWord 0xE2#8 = 0x6200#16 := rfl
private theorem rom_E3 : bootRomWord 0xE3#8 = 0xD0E7#16 := rfl
private theorem rom_E4 : bootRomWord 0xE4#8 = 0x1000#16 := rfl
private theorem rom_E5 : bootRomWord 0xE5#8 = 0x1800#16 := rfl
private theorem rom_E6 : bootRomWord 0xE6#8 = 0xC0A4#16 := rfl
private theorem rom_E7 : bootRomWord 0xE7#8 = 0xF000#16 := rfl

local macro "eval_rom_step" : tactic =>
  `(tactic| (
    dsimp only [bootRomStep, bootRomPmWe]
    try simp only [rom_7F, rom_80, rom_81, rom_82, rom_83, rom_84, rom_85,
      rom_9E, rom_9F, rom_A0, rom_A1, rom_A2, rom_A3, rom_A4, rom_A5, rom_A6, rom_A7,
      rom_DA, rom_DB, rom_DC, rom_DD, rom_DE, rom_DF, rom_E0, rom_E1, rom_E2, rom_E3, rom_E4,
      rom_E5, rom_E6, rom_E7]
    dsimp [coreStep, coreNextAddr, coreExecWord, coreFetchRom, coreResetState, coreRctlVal,
      corePmWe, coreExecuting, RegFile.read, RegFile.write, decodeWord,
      OP_NOP, OP_LDI, OP_MOV, OP_ADD, OP_SUB, OP_AND, OP_OR, OP_XOR, OP_SHF,
      OP_IN, OP_OUT, OP_WAIT, OP_JMP, OP_BZ, OP_BNZ, OP_HALT,
      PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT,
      CTL_UIO_DIR, CTL_UIO_OD, CTL_PM_ADDR, CTL_PM_DATA_HI, CTL_PM_DATA_LO,
      CTL_RUN, CTL_PM_CRC_LO, CTL_PM_CRC_HI, CTL_BOOT_STATUS, CTL_HW_ID,
      CTL_CRC_CFG, CTL_CRC_POLY, CTL_CRC_STATE, CTL_CRC_BIT, CTL_CRC_BYTE, CTL_CRC_NEXT,
      CTL_LINE_CFG, CTL_LINE_PUT, CTL_LINE_OUT, CTL_LINE_STUF]
    try simp only [Bool.not_true, Bool.not_false, Bool.false_eq_true, Bool.or_self,
      Bool.and_self, Bool.false_or, Bool.or_false, Bool.false_and, Bool.and_false,
      Bool.true_and, Bool.and_true, ↓reduceIte]
    try rfl))

/-- L5.5: Concrete Boot-ROM execution of `h_comp` (`PC = 0x7F..0x85`, DR 0013 F8 closure) —
    starting at `PC = 0x7F` with `R0 = comp`, `R1 = 0x01`, `UIO_DIR = count`:
    - When `comp != ~count`, 5 ROM steps branch directly to `reply` (`PC = 0x40`) with
      `R0 = 0x15` (`NAK`) and `pm_we = false` on every step (ZERO words committed to SRAM!).
    - When `comp == ~count`, 7 ROM steps transition to `rx_next` (`PC = 0x0F`) with `R3 = 2` (`h_hi`). -/
theorem bootRom_h_comp_executes_f8_guard (count comp : BitVec 8) (crc : BitVec 16) :
    let s0 : CoreState :=
      { coreResetState with fetch_valid := true, pc := 0x7F#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨comp, 1#8, 0#8, 0#8⟩ }
    let s1 := bootRomStep s0 0#16 crc
    let s2 := bootRomStep s1 0#16 crc
    let s3 := bootRomStep s2 0#16 crc
    let s4 := bootRomStep s3 0#16 crc
    let s5 := bootRomStep s4 0#16 crc
    let s6 := bootRomStep s5 0#16 crc
    let s7 := bootRomStep s6 0#16 crc
    bootRomPmWe s0 0#16 crc = false ∧
    bootRomPmWe s1 0#16 crc = false ∧
    bootRomPmWe s2 0#16 crc = false ∧
    bootRomPmWe s3 0#16 crc = false ∧
    bootRomPmWe s4 0#16 crc = false ∧
    (if comp == ~~~count then
      s7.pc = 0x0F#8 ∧ s7.regs.r3 = 2#8
     else
      s5.pc = 0x40#8 ∧ s5.regs.r0 = 0x15#8) := by
  have hf8 := bootRom_f8_complement_check_iff count comp
  have hsum_all : ∀ x : BitVec 8,
      (((0#1 ++ x) + (0#1 ++ 1#8)).extractLsb' 0 8 == x + 1#8) = true :=
    all_fin256_check _ rfl
  have hsum : ((0#1 ++ (comp ^^^ count)) + (0#1 ++ 1#8)).extractLsb' 0 8 = (comp ^^^ count) + 1#8 :=
    eq_of_beq (hsum_all (comp ^^^ count))
  dsimp only
  have hs1 : bootRomStep
      ({ coreResetState with fetch_valid := true, pc := 0x7F#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨comp, 1#8, 0#8, 0#8⟩ }) 0#16 crc =
      ({ coreResetState with fetch_valid := true, pc := 0x80#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨comp, 1#8, count, 0#8⟩ }) := by eval_rom_step
  have hs2 : bootRomStep
      ({ coreResetState with fetch_valid := true, pc := 0x80#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨comp, 1#8, count, 0#8⟩ }) 0#16 crc =
      ({ coreResetState with fetch_valid := true, pc := 0x81#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨comp ^^^ count, 1#8, count, 0#8⟩, flag_z := ((comp ^^^ count) == 0#8) }) := by eval_rom_step
  have hs3 : bootRomStep
      ({ coreResetState with fetch_valid := true, pc := 0x81#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨comp ^^^ count, 1#8, count, 0#8⟩, flag_z := ((comp ^^^ count) == 0#8) }) 0#16 crc =
      ({ coreResetState with fetch_valid := true, pc := 0x82#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨((0#1 ++ (comp ^^^ count)) + (0#1 ++ 1#8)).extractLsb' 0 8, 1#8, count, 0#8⟩, flag_z := ((((0#1 ++ (comp ^^^ count)) + (0#1 ++ 1#8)).extractLsb' 0 8) == 0#8), flag_c := ((0#1 ++ (comp ^^^ count)) + (0#1 ++ 1#8)).getLsbD 8 }) := by eval_rom_step
  rw [hsum] at hs3
  rw [hs1, hs2, hs3]
  have hs4 : ∀ (fz fc : Bool) (r0 : BitVec 8),
      bootRomStep ({ coreResetState with fetch_valid := true, pc := 0x82#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨r0, 1#8, count, 0#8⟩, flag_z := fz, flag_c := fc }) 0#16 crc =
      ({ coreResetState with fetch_valid := true, pc := 0x83#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨0x15#8, 1#8, count, 0#8⟩, flag_z := fz, flag_c := fc }) := by
    intro fz fc r0; eval_rom_step
  rw [hs4]
  refine ⟨by eval_rom_step, by eval_rom_step, by eval_rom_step, by eval_rom_step, by eval_rom_step, ?_⟩
  by_cases hmatch : comp = ~~~count
  · have hzero : ((comp ^^^ count) + 1#8 == 0#8) = true := hf8.mpr hmatch
    have hbeq : (comp == ~~~count) = true := beq_iff_eq.mpr hmatch
    rw [hbeq, hzero]
    simp only [↓reduceIte]
    have hs5 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0x83#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨0x15#8, 1#8, count, 0#8⟩, flag_z := true, flag_c := ((0#1 ++ (comp ^^^ count)) + (0#1 ++ 1#8)).getLsbD 8 }) 0#16 crc =
        ({ coreResetState with fetch_valid := true, pc := 0x84#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨0x15#8, 1#8, count, 0#8⟩, flag_z := true, flag_c := ((0#1 ++ (comp ^^^ count)) + (0#1 ++ 1#8)).getLsbD 8 }) := by eval_rom_step
    have hs6 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0x84#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨0x15#8, 1#8, count, 0#8⟩, flag_z := true, flag_c := ((0#1 ++ (comp ^^^ count)) + (0#1 ++ 1#8)).getLsbD 8 }) 0#16 crc =
        ({ coreResetState with fetch_valid := true, pc := 0x85#8, uio_dir := count, uio_od := 0xFF#8, regs := ⟨0x15#8, 1#8, count, 2#8⟩, flag_z := true, flag_c := ((0#1 ++ (comp ^^^ count)) + (0#1 ++ 1#8)).getLsbD 8 }) := by eval_rom_step
    rw [hs5, hs6]
    constructor <;> eval_rom_step
  · have hnonzero : ((comp ^^^ count) + 1#8 == 0#8) = false := by
      cases h : ((comp ^^^ count) + 1#8 == 0#8)
      · rfl
      · exfalso; exact hmatch (hf8.mp h)
    have hbeq : (comp == ~~~count) = false := beq_false_of_ne hmatch
    rw [hbeq, hnonzero]
    simp only [Bool.false_eq_true, ↓reduceIte]
    constructor <;> eval_rom_step

private theorem crc16Words_replicate_zero :
    ∀ n : Nat, crc16Words (List.replicate n 0x0000#16) = 0x0000#16
  | 0 => rfl
  | n + 1 => by
    have hstep : crc16Word 0x0000#16 0x0000#16 = 0x0000#16 := rfl
    change List.foldl crc16Word (crc16Word 0x0000#16 0x0000#16) (List.replicate n 0x0000#16) = 0x0000#16
    rw [hstep]
    exact crc16Words_replicate_zero n

/-- L5.6: DR 0013 Finding F1 hazard proof — an all-zero 256-word SRAM / dead-MISO flash image
    evaluates to `PM_CRC == 0x0000`, proving why the explicit `word255 != 0x0000` guard is essential. -/
theorem bootRom_f1_all_zero_sram_has_zero_crc :
    crc16Words (List.replicate 256 0x0000#16) = 0x0000#16 :=
  crc16Words_replicate_zero 256

private theorem list_replicate_add {α : Type} :
    ∀ (a b : Nat) (x : α), List.replicate (a + b) x = List.replicate a x ++ List.replicate b x
  | 0, b, _ => by rw [Nat.zero_add]; rfl
  | a + 1, b, x => by rw [Nat.succ_add]; exact congrArg (x :: ·) (list_replicate_add a b x)

private def crc16WordsChunk16 (c : BitVec 16) : Nat → BitVec 16
  | 0 => c
  | k + 1 => crc16WordsChunk16 (crc16Words (List.replicate 16 0xFFFF#16) c) k

private theorem crc16Words_chunk16_eq :
    ∀ (k : Nat) (c : BitVec 16), crc16Words (List.replicate (16 * k) 0xFFFF#16) c = crc16WordsChunk16 c k
  | 0, _ => rfl
  | k + 1, c => by
    have hmul : 16 * (k + 1) = 16 + 16 * k := by omega
    rw [hmul]
    unfold crc16Words
    rw [list_replicate_add, List.foldl_append]
    exact crc16Words_chunk16_eq k (crc16Words (List.replicate 16 0xFFFF#16) c)

private theorem chunk16_step (c next : BitVec 16) (k : Nat)
    (h : crc16Words (List.replicate 16 0xFFFF#16) c = next) :
    crc16WordsChunk16 c (k + 1) = crc16WordsChunk16 next k := by
  change crc16WordsChunk16 (crc16Words (List.replicate 16 0xFFFF#16) c) k = crc16WordsChunk16 next k
  rw [h]

set_option maxRecDepth 8192 in
/-- L5.7: Blank `0xFFFF` 256-word SPI flash has non-zero `CRC-16/XMODEM` (`0x7FA1 != 0x0000`),
    proving an unprogrammed SPI flash is deterministically rejected by `PM_CRC == 0x0000`. -/
theorem bootRom_f1_blank_0xFF_flash_nonzero_crc :
    crc16Words (List.replicate 256 0xFFFF#16) ≠ 0x0000#16 := by
  have hval : crc16Words (List.replicate 256 0xFFFF#16) = 0x7FA1#16 := by
    have h256 : (256 : Nat) = 16 * 16 := rfl
    rw [h256, crc16Words_chunk16_eq 16 0#16]
    rw [chunk16_step 0x0000#16 0x84B4#16 15 rfl]
    rw [chunk16_step 0x84B4#16 0x278E#16 14 rfl]
    rw [chunk16_step 0x278E#16 0x8A16#16 13 rfl]
    rw [chunk16_step 0x8A16#16 0xEDA9#16 12 rfl]
    rw [chunk16_step 0xEDA9#16 0xEAFD#16 11 rfl]
    rw [chunk16_step 0xEAFD#16 0x9131#16 10 rfl]
    rw [chunk16_step 0x9131#16 0x7558#16 9  rfl]
    rw [chunk16_step 0x7558#16 0x1AC7#16 8  rfl]
    rw [chunk16_step 0x1AC7#16 0x30D1#16 7  rfl]
    rw [chunk16_step 0x30D1#16 0x8689#16 6  rfl]
    rw [chunk16_step 0x8689#16 0x96A9#16 5  rfl]
    rw [chunk16_step 0x96A9#16 0x955C#16 4  rfl]
    rw [chunk16_step 0x955C#16 0xFE13#16 3  rfl]
    rw [chunk16_step 0xFE13#16 0x7046#16 2  rfl]
    rw [chunk16_step 0x7046#16 0x7079#16 1  rfl]
    rw [chunk16_step 0x7079#16 0x7FA1#16 0  rfl]
    rfl
  rw [hval]
  decide

/-- L5.8: Concrete Boot-ROM execution of `warm_start` verdict (`PC = 0x9E..0xA3`) —
    starting at `0x9E` with `R0 = word255[15:8], R1 = word255[7:0], R2 = 0, R3 = 1` and `pm_crc`:
    - If `word255 == 0x0000`, branches in 2 steps to `uart_load` (`PC = 0x09`), refusing to run.
    - If `word255 != 0x0000` and `pm_crc != 0x0000`, branches in 6 steps to `uart_load` (`PC = 0x09`).
    - If `word255 != 0x0000` and `pm_crc == 0x0000`, enters `run_image` (`PC = 0xA4`) in 6 steps! -/

theorem bootRom_warm_start_verdict_guards_run (word255 pm_crc : BitVec 16) :
    let w_hi := word255.extractLsb' 8 8
    let w_lo := word255.extractLsb' 0 8
    let s0 : CoreState :=
      { coreResetState with fetch_valid := true, pc := 0x9E#8, regs := ⟨w_hi, w_lo, 0#8, 1#8⟩ }
    let s1 := bootRomStep s0 0#16 pm_crc
    let s2 := bootRomStep s1 0#16 pm_crc
    let s3 := bootRomStep s2 0#16 pm_crc
    let s4 := bootRomStep s3 0#16 pm_crc
    let s5 := bootRomStep s4 0#16 pm_crc
    let s6 := bootRomStep s5 0#16 pm_crc
    if word255 == 0x0000#16 then
      s2.pc = 0x09#8 ∧ s2.rom_exit = false
    else if !(pm_crc == 0x0000#16) then
      s6.pc = 0x09#8 ∧ s6.rom_exit = false
    else
      s6.pc = 0xA4#8 ∧ s6.regs = ⟨0#8, 0#8, 0#8, 1#8⟩ ∧ s6.rom_exit = false := by
  have hw_or := (word16_bytes_or_eq_zero word255).1
  have hc_or := (word16_bytes_or_eq_zero pm_crc).1
  dsimp only
  have hs1 : bootRomStep
      ({ coreResetState with fetch_valid := true, pc := 0x9E#8, regs := ⟨word255.extractLsb' 8 8, word255.extractLsb' 0 8, 0#8, 1#8⟩ }) 0#16 pm_crc =
      ({ coreResetState with fetch_valid := true, pc := 0x9F#8, regs := ⟨word255.extractLsb' 8 8 ||| word255.extractLsb' 0 8, word255.extractLsb' 0 8, 0#8, 1#8⟩, flag_z := ((word255.extractLsb' 8 8 ||| word255.extractLsb' 0 8) == 0#8) }) := by
    eval_rom_step
  rw [hw_or] at hs1
  rw [hs1]
  by_cases hw0 : (word255 == 0x0000#16) = true
  · rw [hw0]
    simp only [↓reduceIte]
    constructor <;> eval_rom_step
  · have hw0f : (word255 == 0x0000#16) = false := Bool.eq_false_iff.mpr hw0
    rw [hw0f]
    simp only [Bool.false_eq_true, ↓reduceIte]
    have hs2 : bootRomStep
        ({ coreResetState with fetch_valid := true, pc := 0x9F#8, regs := ⟨word255.extractLsb' 8 8 ||| word255.extractLsb' 0 8, word255.extractLsb' 0 8, 0#8, 1#8⟩, flag_z := false }) 0#16 pm_crc =
        ({ coreResetState with fetch_valid := true, pc := 0xA0#8, regs := ⟨word255.extractLsb' 8 8 ||| word255.extractLsb' 0 8, word255.extractLsb' 0 8, 0#8, 1#8⟩, flag_z := false }) := by
      eval_rom_step
    have hs3 : bootRomStep
        ({ coreResetState with fetch_valid := true, pc := 0xA0#8, regs := ⟨word255.extractLsb' 8 8 ||| word255.extractLsb' 0 8, word255.extractLsb' 0 8, 0#8, 1#8⟩, flag_z := false }) 0#16 pm_crc =
        ({ coreResetState with fetch_valid := true, pc := 0xA1#8, regs := ⟨pm_crc.extractLsb' 8 8, word255.extractLsb' 0 8, 0#8, 1#8⟩, flag_z := false }) := by
      eval_rom_step
    have hs4 : bootRomStep
        ({ coreResetState with fetch_valid := true, pc := 0xA1#8, regs := ⟨pm_crc.extractLsb' 8 8, word255.extractLsb' 0 8, 0#8, 1#8⟩, flag_z := false }) 0#16 pm_crc =
        ({ coreResetState with fetch_valid := true, pc := 0xA2#8, regs := ⟨pm_crc.extractLsb' 8 8, pm_crc.extractLsb' 0 8, 0#8, 1#8⟩, flag_z := false }) := by
      eval_rom_step
    have hs5 : bootRomStep
        ({ coreResetState with fetch_valid := true, pc := 0xA2#8, regs := ⟨pm_crc.extractLsb' 8 8, pm_crc.extractLsb' 0 8, 0#8, 1#8⟩, flag_z := false }) 0#16 pm_crc =
        ({ coreResetState with fetch_valid := true, pc := 0xA3#8, regs := ⟨pm_crc.extractLsb' 8 8 ||| pm_crc.extractLsb' 0 8, pm_crc.extractLsb' 0 8, 0#8, 1#8⟩, flag_z := ((pm_crc.extractLsb' 8 8 ||| pm_crc.extractLsb' 0 8) == 0#8) }) := by
      eval_rom_step
    rw [hc_or] at hs5
    rw [hs2, hs3, hs4, hs5]
    by_cases hc0 : pm_crc = 0x0000#16
    · subst hc0
      simp only [beq_self_eq_true, Bool.not_true, Bool.false_eq_true, ↓reduceIte]
      refine ⟨?_, ?_, ?_⟩ <;> eval_rom_step
    · have hc0f : (pm_crc == 0x0000#16) = false := beq_false_of_ne hc0
      rw [hc0f]
      simp only [Bool.not_false, ↓reduceIte]
      constructor <;> eval_rom_step

/-- L5.9: Concrete Boot-ROM execution of `spi_boot` verdict (`PC = 0xDA..0xE7`) —
    starting at `PC = 0xDA` with `R3 = 0x04`, SRAM word 255 = `word255`, and `pm_crc`:
    - If `pm_crc != 0x0000`, branches to `spi_fail` (`0xE7`, `HALT`) and halts (`s5.halted = true`).
    - If `pm_crc == 0x0000` and `word255 == 0x0000`, reads word 255 via `RCTL PM_DATA_HI/LO`,
      branches to `spi_fail` (`0xE7`), and halts (`s12.halted = true`).
    - If `pm_crc == 0x0000` and `word255 != 0x0000`, enters `run_image` (`PC = 0xA4`) with
      `regs = ⟨0, 0, 0, 4⟩` and `rom_exit = false`! -/
theorem bootRom_spi_boot_verdict_guards_run_and_halts_on_fail (word255 pm_crc : BitVec 16) :
    let s0 : CoreState :=
      { coreResetState with fetch_valid := true, pc := 0xDA#8, regs := ⟨0#8, 0#8, 0#8, 4#8⟩ }
    let s1  := bootRomStep s0  word255 pm_crc
    let s2  := bootRomStep s1  word255 pm_crc
    let s3  := bootRomStep s2  word255 pm_crc
    let s4  := bootRomStep s3  word255 pm_crc
    let s5  := bootRomStep s4  word255 pm_crc
    let s6  := bootRomStep s5  word255 pm_crc
    let s7  := bootRomStep s6  word255 pm_crc
    let s8  := bootRomStep s7  word255 pm_crc
    let s9  := bootRomStep s8  word255 pm_crc
    let s10 := bootRomStep s9  word255 pm_crc
    let s11 := bootRomStep s10 word255 pm_crc
    let s12 := bootRomStep s11 word255 pm_crc
    let s13 := bootRomStep s12 word255 pm_crc
    let s14 := bootRomStep s13 word255 pm_crc
    if !(pm_crc == 0x0000#16) then
      s4.pc = 0xE7#8 ∧ s5.halted = true ∧ s5.rom_exit = false
    else if word255 == 0x0000#16 then
      s11.pc = 0xE7#8 ∧ s12.halted = true ∧ s12.rom_exit = false
    else
      s14.pc = 0xA4#8 ∧ s14.regs = ⟨0#8, 0#8, 0#8, 4#8⟩ ∧ s14.rom_exit = false := by
  have hc_or := (word16_bytes_or_eq_zero pm_crc).1
  have hw_or := (word16_bytes_or_eq_zero word255).2
  dsimp only
  have hs1 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xDA#8, regs := ⟨0#8, 0#8, 0#8, 4#8⟩ }) word255 pm_crc =
      ({ coreResetState with fetch_valid := true, pc := 0xDB#8, regs := ⟨pm_crc.extractLsb' 8 8, 0#8, 0#8, 4#8⟩ }) := by eval_rom_step
  have hs2 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xDB#8, regs := ⟨pm_crc.extractLsb' 8 8, 0#8, 0#8, 4#8⟩ }) word255 pm_crc =
      ({ coreResetState with fetch_valid := true, pc := 0xDC#8, regs := ⟨pm_crc.extractLsb' 8 8, pm_crc.extractLsb' 0 8, 0#8, 4#8⟩ }) := by eval_rom_step
  have hs3 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xDC#8, regs := ⟨pm_crc.extractLsb' 8 8, pm_crc.extractLsb' 0 8, 0#8, 4#8⟩ }) word255 pm_crc =
      ({ coreResetState with fetch_valid := true, pc := 0xDD#8, regs := ⟨pm_crc.extractLsb' 8 8 ||| pm_crc.extractLsb' 0 8, pm_crc.extractLsb' 0 8, 0#8, 4#8⟩, flag_z := ((pm_crc.extractLsb' 8 8 ||| pm_crc.extractLsb' 0 8) == 0#8) }) := by eval_rom_step
  rw [hc_or] at hs3
  rw [hs1, hs2, hs3]
  by_cases hc0 : pm_crc = 0x0000#16
  · subst hc0
    simp only [beq_self_eq_true, Bool.not_true, Bool.false_eq_true, ↓reduceIte]
    have hs4 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xDD#8, regs := ⟨(0x0000#16).extractLsb' 8 8 ||| (0x0000#16).extractLsb' 0 8, (0x0000#16).extractLsb' 0 8, 0#8, 4#8⟩, flag_z := true }) word255 0#16 =
        ({ coreResetState with fetch_valid := true, pc := 0xDE#8, regs := ⟨0#8, 0#8, 0#8, 4#8⟩, flag_z := true }) := by eval_rom_step
    have hs5 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xDE#8, regs := ⟨0#8, 0#8, 0#8, 4#8⟩, flag_z := true }) word255 0#16 =
        ({ coreResetState with fetch_valid := true, pc := 0xDF#8, regs := ⟨0#8, 0#8, 0xFF#8, 4#8⟩, flag_z := true }) := by eval_rom_step
    have hs6 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xDF#8, regs := ⟨0#8, 0#8, 0xFF#8, 4#8⟩, flag_z := true }) word255 0#16 =
        ({ coreResetState with fetch_valid := true, pc := 0xE0#8, regs := ⟨0#8, 0#8, 0xFF#8, 4#8⟩, pm_addr_r := 0xFF#8, flag_z := true }) := by eval_rom_step
    have hs7 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xE0#8, regs := ⟨0#8, 0#8, 0xFF#8, 4#8⟩, pm_addr_r := 0xFF#8, flag_z := true }) word255 0#16 =
        ({ coreResetState with fetch_valid := true, pc := 0xE0#8, regs := ⟨0#8, 0#8, 0xFF#8, 4#8⟩, pm_addr_r := 0xFF#8, ctl_stall := true, stall_pmrd := true, stall_rd := 2#2, flag_z := true }) := by eval_rom_step
    have hs8 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xE0#8, regs := ⟨0#8, 0#8, 0xFF#8, 4#8⟩, pm_addr_r := 0xFF#8, ctl_stall := true, stall_pmrd := true, stall_rd := 2#2, flag_z := true }) word255 0#16 =
        ({ coreResetState with fetch_valid := true, pc := 0xE1#8, regs := ⟨0#8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0xFF#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := true }) := by eval_rom_step
    have hs9 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xE1#8, regs := ⟨0#8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0xFF#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := true }) word255 0#16 =
        ({ coreResetState with fetch_valid := true, pc := 0xE2#8, regs := ⟨word255.extractLsb' 0 8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := true }) := by eval_rom_step
    have hs10 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xE2#8, regs := ⟨word255.extractLsb' 0 8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := true }) word255 0#16 =
        ({ coreResetState with fetch_valid := true, pc := 0xE3#8, regs := ⟨word255.extractLsb' 0 8 ||| word255.extractLsb' 8 8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := ((word255.extractLsb' 0 8 ||| word255.extractLsb' 8 8) == 0#8) }) := by eval_rom_step
    rw [hw_or] at hs10
    rw [hs4, hs5, hs6, hs7, hs8, hs9, hs10]
    by_cases hw0 : word255 = 0x0000#16
    · subst hw0
      simp only [beq_self_eq_true, ↓reduceIte]
      have hs11 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xE3#8, regs := ⟨(0x0000#16).extractLsb' 0 8 ||| (0x0000#16).extractLsb' 8 8, 0#8, (0x0000#16).extractLsb' 8 8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := (0x0000#16).extractLsb' 0 8, stall_rd := 2#2, flag_z := true }) 0x0000#16 0#16 =
          ({ coreResetState with fetch_valid := true, pc := 0xE7#8, regs := ⟨0#8, 0#8, 0#8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := 0#8, stall_rd := 2#2, flag_z := true }) := by eval_rom_step
      rw [hs11]
      refine ⟨rfl, ?_, ?_⟩ <;> eval_rom_step
    · have hw0f : (word255 == 0x0000#16) = false := beq_false_of_ne hw0
      rw [hw0f]
      simp only [Bool.false_eq_true, ↓reduceIte]
      have hs11 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xE3#8, regs := ⟨word255.extractLsb' 0 8 ||| word255.extractLsb' 8 8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := false }) word255 0#16 =
          ({ coreResetState with fetch_valid := true, pc := 0xE4#8, regs := ⟨word255.extractLsb' 0 8 ||| word255.extractLsb' 8 8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := false }) := by eval_rom_step
      have hs12 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xE4#8, regs := ⟨word255.extractLsb' 0 8 ||| word255.extractLsb' 8 8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := false }) word255 0#16 =
          ({ coreResetState with fetch_valid := true, pc := 0xE5#8, regs := ⟨0#8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := false }) := by eval_rom_step
      have hs13 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xE5#8, regs := ⟨0#8, 0#8, word255.extractLsb' 8 8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := false }) word255 0#16 =
          ({ coreResetState with fetch_valid := true, pc := 0xE6#8, regs := ⟨0#8, 0#8, 0#8, 4#8⟩, pm_addr_r := 0x00#8, pm_lo := word255.extractLsb' 0 8, stall_rd := 2#2, flag_z := false }) := by eval_rom_step
      rw [hs11, hs12, hs13]
      refine ⟨?_, ?_, ?_⟩ <;> eval_rom_step
  · have hc0f : (pm_crc == 0x0000#16) = false := beq_false_of_ne hc0
    rw [hc0f]
    simp only [Bool.not_false, ↓reduceIte]
    have hs4 : bootRomStep ({ coreResetState with fetch_valid := true, pc := 0xDD#8, regs := ⟨pm_crc.extractLsb' 8 8 ||| pm_crc.extractLsb' 0 8, pm_crc.extractLsb' 0 8, 0#8, 4#8⟩, flag_z := false }) word255 pm_crc =
        ({ coreResetState with fetch_valid := true, pc := 0xE7#8, regs := ⟨pm_crc.extractLsb' 8 8 ||| pm_crc.extractLsb' 0 8, pm_crc.extractLsb' 0 8, 0#8, 4#8⟩, flag_z := false }) := by eval_rom_step
    rw [hs4]
    refine ⟨rfl, ?_, ?_⟩ <;> eval_rom_step

/-- L5.10: Concrete Boot-ROM execution of `run_image` (`PC = 0xA4..0xA7` + `WCTL RUN` stall cycle) —
    starting at `PC = 0xA4` with `R0 = R1 = R2 = 0` and any non-zero `R3 != 0` (`1` from
    `warm_start`/`uart`, `4` from `spi_boot`), 5 clock cycles restore `regs = RegFile.zero`,
    `flag_z = false`, `flag_c = false`, `pc = 0x00`, and flip `rom_exit: false -> true`
    (`coreFetchRom = false`, `corePmFetch = true`) for clean verified SRAM handover! -/
theorem bootRom_run_image_handover_clears_state_and_exits_rom
    (r3 : BitVec 8) (hr3 : (r3 == 0#8) = false) (fz fc : Bool) :
    let s0 : CoreState :=
      { coreResetState with fetch_valid := true, pc := 0xA4#8, regs := ⟨0#8, 0#8, 0#8, r3⟩, flag_z := fz, flag_c := fc }
    let s1 := bootRomStep s0 0#16 0#16
    let s2 := bootRomStep s1 0#16 0#16
    let s3 := bootRomStep s2 0#16 0#16
    let s4 := bootRomStep s3 0#16 0#16
    let s5 := bootRomStep s4 0#16 0#16
    s4.ctl_stall = true ∧ s4.stall_run = true ∧ s4.rom_exit = false ∧
    s5.rom_exit = true ∧
    coreFetchRom s5 false = false ∧
    corePmFetch s5 false = true ∧
    s5.pc = 0x00#8 ∧
    s5.regs = RegFile.zero ∧
    s5.flag_z = false ∧
    s5.flag_c = false ∧
    coreExecuting s5 true = true := by
  have hor3 : (r3 ||| r3) = r3 := by
    apply BitVec.eq_of_getLsbD_eq; intro i _; simp
  dsimp only
  have hs1 : bootRomStep
      ({ coreResetState with fetch_valid := true, pc := 0xA4#8, regs := ⟨0#8, 0#8, 0#8, r3⟩, flag_z := fz, flag_c := fc }) 0#16 0#16 =
      ({ coreResetState with fetch_valid := true, pc := 0xA5#8, regs := ⟨0#8, 0#8, 0#8, r3 ||| r3⟩, flag_z := ((r3 ||| r3) == 0#8), flag_c := fc }) := by
    eval_rom_step
  rw [hor3, hr3] at hs1
  rw [hs1]
  have hs2 : bootRomStep
      ({ coreResetState with fetch_valid := true, pc := 0xA5#8, regs := ⟨0#8, 0#8, 0#8, r3⟩, flag_z := false, flag_c := fc }) 0#16 0#16 =
      ({ coreResetState with fetch_valid := true, pc := 0xA6#8, regs := ⟨0#8, 0#8, 0#8, 0#8⟩, flag_z := false, flag_c := fc }) := by
    eval_rom_step
  rw [hs2]
  have hs3 : bootRomStep
      ({ coreResetState with fetch_valid := true, pc := 0xA6#8, regs := ⟨0#8, 0#8, 0#8, 0#8⟩, flag_z := false, flag_c := fc }) 0#16 0#16 =
      ({ coreResetState with fetch_valid := true, pc := 0xA7#8, regs := ⟨0#8, 0#8, 0#8, 0#8⟩, flag_z := false, flag_c := false }) := by
    eval_rom_step
  rw [hs3]
  have hs4 : bootRomStep
      ({ coreResetState with fetch_valid := true, pc := 0xA7#8, regs := ⟨0#8, 0#8, 0#8, 0#8⟩, flag_z := false, flag_c := false }) 0#16 0#16 =
      ({ coreResetState with fetch_valid := true, pc := 0xA7#8, regs := ⟨0#8, 0#8, 0#8, 0#8⟩, flag_z := false, flag_c := false, ctl_stall := true, stall_run := true }) := by
    eval_rom_step
  rw [hs4]
  have hs5 : bootRomStep
      ({ coreResetState with fetch_valid := true, pc := 0xA7#8, regs := ⟨0#8, 0#8, 0#8, 0#8⟩, flag_z := false, flag_c := false, ctl_stall := true, stall_run := true }) 0#16 0#16 =
      ({ coreResetState with fetch_valid := true, pc := 0x00#8, regs := ⟨0#8, 0#8, 0#8, 0#8⟩, flag_z := false, flag_c := false, rom_exit := true }) := by
    eval_rom_step
  rw [hs5]
  exact ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩

end Layer5BootRom
