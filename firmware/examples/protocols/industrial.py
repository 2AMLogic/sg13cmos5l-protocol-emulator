"""Synthetic frames at the digital boundary of each bus transceiver."""
from engine import Example, delay, wave


def low_bits(value, count):
    return [(value >> i) & 1 for i in range(count)]


def uart(octets, baud, even=False, knx=False, idle_bits=0):
    width = round(50_000_000 / baud)
    runs = [(0 if knx else 1, width)]
    for data in octets:
        bits = [0] + low_bits(data, 8)
        if even:
            bits.append(data.bit_count() % 2)
        for bit in bits + [1]:
            if knx:
                # Active-high TX input to a KNX front end. Pull back after 35 us.
                runs.extend([(1, 1750), (0, width-1750)] if not bit else [(0, width)])
            else:
                runs.append((bit, width))
        if idle_bits:
            runs.append((1, idle_bits*width))
    return wave(runs)


def track():
    # Dummy symbols only. Negative-true data is stable before each falling strobe.
    marks = (11, 1, 2, 15)
    bits = []
    lrc = 0
    for n in marks:
        lrc ^= n
    for n in (*marks, lrc):
        bits += low_bits(n, 4) + [1 - n.bit_count() % 2]
    runs = [(3, 5000)]
    for b in bits:
        d = 1-b
        runs += [(2+d, 1250), (d, 2500), (2+d, 1250)]
    return wave(runs + [(3, 2)])


def aiken():
    runs = []
    polarity = 0
    for b in low_bits(0xA6, 8):
        for _ in range(b + 1):
            polarity ^= 1
            runs.append((polarity, 2500 if b else 5000))
    return wave(runs + [(polarity ^ 1, 2)])


def x10():
    # Synthetic 60 Hz reference. This is a carrier gate on a logic pin.
    slots = [1, 1, 1, 0]
    for b in (0, 1, 1, 0, 0, 1, 1, 0, 0):  # house A, unit 1
        slots += [b, 1-b]
    runs = []
    for i, bit in enumerate(slots * 2):
        ticks = round((i+1)*50_000_000/120) - round(i*50_000_000/120)
        runs.extend([(1, 50000), (0, ticks-50000)] if bit else [(0, ticks)])
    return wave(runs)


def manchester(bits, half):
    return wave([(level, half) for b in bits for level in (b, 1-b)] + [(0, 2)])


def pa_header():
    # IEC 61158-2 start delimiter. N+ and N− omit the mid-bit transition.
    pairs = ["10", "01"] * 4 + ["10", "11", "00", "10", "01", "00", "11", "01"]
    return wave([(int(level), 800) for pair in pairs for level in pair] + [(0, 2)])


def skip_rom():
    # Reset, wait for a presence pulse, then transmit 0xCC LSB first.
    code = f"""LDI R0, 0
LDI R1, 1
WCTL UIO_OD, R1
{delay(24999, 'reset')}WCTL UIO_OD, R0
{delay(3499, 'presence')}IN R3, UIO_IN
AND R3, R1
BNZ missing
{delay(21496, 'recover')}"""
    for i, bit in enumerate(low_bits(0xCC, 8)):
        ticks = 300 if bit else 3000
        code += ("WCTL UIO_OD, R1\n" + delay(ticks-1, f"lo{i}")
                 + "WCTL UIO_OD, R0\n" + delay(3499-ticks, f"hi{i}"))
    return code + """OUT UO_OUT, R1
HALT
missing: LDI R1, 255
OUT UO_OUT, R1
HALT
"""


def crc8(data, polynomial, reflected):
    value = 255
    for octet in data:
        value ^= octet
        for _ in range(8):
            if reflected:
                value = (value >> 1) ^ (polynomial if value & 1 else 0)
            else:
                value = ((value << 1) & 255) ^ (polynomial if value >= 128 else 0)
    return value ^ 255


def j1850(pwm):
    data = [0x61 if pwm else 0x68, 0x6a, 0xf1, 1, 0]
    data.append(crc8(data, 0x1d, False))
    runs = [(1, 1600), (0, 800)] if pwm else [(1, 10000)]
    for octet in data:
        for i, bit in enumerate(reversed(low_bits(octet, 8))):
            if pwm:
                active = 400 if bit else 800
                runs += [(1, active), (0, 1200-active)]
            else:
                # Passive 0 is short. The sense reverses for active bits.
                runs.append((i % 2, 3200 if i % 2 == bit else 6400))
    return wave(runs + [(0, 2)])


def examples():
    def tx(key, name, rate, role, program, source, pins="UO0 digital TX"):
        return Example(key, name, rate, role, pins, program, source)

    yield tx("track2", "Clock-and-Data / ABA Track II", "10 kbit/s", "Synthetic ;12? with odd parity and LRC",
             track(), "https://www.keyless.com/wp-content/uploads/2018/12/K1Multi.pdf",
             "UO0 inverted data, UO1 falling strobe")
    yield tx("aiken", "F2F / Aiken biphase", "10 kbit/s", "Bit boundaries and mid-cell transitions for one byte",
             aiken(), "https://docs.rs/magstripe-rs/latest/magstripe_rs/")
    yield tx("x10", "X10", "60 bit/s", "Repeated A1 address with complemented slots, synthetic zero crossings",
             x10(), "https://ww1.microchip.com/downloads/en/AppNotes/00236B.pdf#page=13", "UO0 burst gate")
    yield tx("knx", "KNX TP1", "9,600 bit/s", "Control octet 0xBC with even parity and 35 µs active pulses",
             uart([0xBC], 9600, True, True), "https://www.st.com/resource/en/datasheet/stknx.pdf")
    header = [0, 2, 1, 0, 0]
    yield tx("bacnet", "BACnet MS/TP", "38,400 baud", "Token frame from station 1 to 2 with header CRC",
             uart([85, 255, *header, crc8(header, 0x81, True)], 38400),
             "https://docs.rs/bacnet-transport/latest/bacnet_transport/mstp_frame/index.html")
    yield tx("profibus", "PROFIBUS PA", "31.25 kbit/s", "Manchester preamble and start delimiter with N+ and N− symbols",
             pa_header(), "https://www.draeger.com/Content/Documents/Products/PROFIBUS-PA-system-descr_e_Aug07.pdf")
    # TYPE_0 MC = read direct parameter 2. Compressing 0x52 XOR 0xA2 = 0xF0
    # gives six zero parity bits under the specification's equation A.1.
    yield tx("io_link", "IO-Link", "230.4 kbaud", "COM3 TYPE_0 MinCycleTime read request with checksum and even parity",
             uart([0xA2, 0x00], 230400, True),
             "https://io-link.com/fileadmin/user_upload/Downloads/Package_2024/IOL-Interface-Spec_10002_V114_Jun24.pdf")
    yield tx("mbus", "M-Bus", "2,400 baud", "SND_NKE short frame with checksum to address 1",
             uart([16, 64, 1, 65, 22], 2400, True), "https://m-bus.com/documentation-wired/05-data-link-layer")
    yield tx("opentherm", "OpenTherm", "1 kbit/s", "Read boiler temperature, ID 25, parity and start/stop",
             manchester([1] + list(reversed(low_bits(0x80190000, 32))) + [1], 25000),
             "https://ihormelnyk.com/Content/Pages/opentherm_library/Opentherm%20Protocol%20v2-2.pdf")
    yield tx("ebus", "eBUS", "2,400 baud", "SYN symbol 0xAA, 8N1",
             uart([0xAA], 2400), "https://www.stroimdom.com.ua/applications/core/interface/file/attachment.php?id=418506")
    yield tx("microlan", "Dallas MicroLAN", "70 µs slots", "Reset, presence detection and Skip ROM",
             skip_rom(), "https://www.analog.com/en/resources/technical-articles/2022/07/16/06/40/software-methods-to-achieve-robust-1wirereg-communication-in-ibuttonreg-applications.html",
             "UIO0 open drain, UO status")
    bits = low_bits(0x165, 10)
    yield tx("psi5", "PSI5", "125 kbit/s", "Two start bits, 10-bit sensor word and even parity",
             manchester([0, 0] + bits + [sum(bits) % 2], 200),
             "https://cdn.teledynelecroy.com/files/appnotes/decoding_psl5_with_the_manchester_configurable_protocol_decoder_application_brief.pdf")
    yield tx("vpw", "SAE J1850 VPW", "10.4 kbit/s nominal", "Diagnostic request with CRC and alternating pulse sense",
             j1850(False), "https://www.nxp.com/docs/en/application-note/AN1731.pdf")
    yield tx("pwm", "SAE J1850 PWM", "41.6 kbit/s", "Diagnostic request with CRC and passive end of frame",
             j1850(True), "https://acute-technology-inc.github.io/support-docs/protocols/sae-j1850/")
    yield tx("kline", "ISO 9141-2 K-line", "10,400 baud", "Supported PID request with checksum and 5.77 ms gaps after initialization",
             uart([0x68, 0x6A, 0xF1, 1, 0, 0xC4], 10400, idle_bits=60), "https://ecad.tu-sofia.bg/et/2005/pdf/Paper098-P_Dzhelekarski2.pdf")
