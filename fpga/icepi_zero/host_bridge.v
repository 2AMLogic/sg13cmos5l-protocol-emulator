/*
 * Copyright (c) 2026 2AMLogic
 * SPDX-License-Identifier: Apache-2.0
 *
 * Protocol-neutral USB-UART Host Control & 24-Channel Cycle-Exact RLE
 * Logic-Analyzer Bridge for the Icepi Zero ECP5 FPGA Twin (`fpga/icepi_zero/`).
 *
 * Lives strictly OUTSIDE `tt_um_2amlogic_protocol_emulator` as testbench-on-FPGA
 * bench instrumentation (no target-protocol hardware assist; the 4-engine DR 0027
 * DUT executes unmodified firmware at the native 50 MHz / 20 ns ASIC clock).
 *
 * Capabilities over the Icepi Zero's single onboard FT231X USB-C UART:
 *   1. Stage 1..1024 16-bit firmware words into any of the 4 engine banks (`0..3`)
 *      of a 1024x16 ECP5 `DP16KD` staging BRAM with hardware CRC-16/XMODEM link
 *      verification (`CMD_STAGE_PROG` for single-bank 0, `CMD_STAGE_BANK` for
 *      arbitrary DR 0027 multi-engine banks `0..3`).
 *   2. Deterministically pulse `dut_rst_n`, drive `ui_in[7]` (`MODE`),
 *      `ui_in[3:2]` (DR 0027 SRAM bank select `0..3`), and `ui_in[0]`
 *      (`serial_in`) at 1 bit per 50 MHz clock with zero inter-bank stray shift
 *      clocks, read back both bytes of each loaded bank's hardware `PM_CRC` from
 *      `dut_uo_out[7:0]` via `ui_in[1]` = 0/1, fold them into a verified digest,
 *      and abort before `run_phase` on any CRC mismatch (`CMD_EXEC`).
 *   3. Release into `run_phase` (either after single/multi-bank serial load or
 *      directly into the on-chip Boot ROM under any of the 4 `ui_in[6:5]` straps)
 *      and capture a lossless, cycle-exact 24-bit `{uio_oe[7:0], uio_out[7:0],
 *      uo_out[7:0]}` run-length-encoded (RLE) waveform trace into ECP5 `DP16KD`
 *      trace BRAM.
 *   4. Stream checksummed 40-bit RLE transition records (`{run16, uio_oe8,
 *      uio_out8, uo_out8}`) back to the host for grading by
 *      `verification/reference_models/` (`CMD_READ_TRACE`).
 *
 * Wire framing (8N1, default 1,000,000 baud @ 50 MHz -> CLKS_PER_BIT = 50):
 *   Host -> Bridge requests start with sync byte `0xA5`, command byte:
 *     0x01 CMD_PING        : [A5 01] -> [5A 81 'I' 'C' 'P' '2' version status]
 *     0x02 CMD_SET_CFG     : [A5 02 load_ui run_ui host_mask]
 *                            -> [5A 82 load_ui run_ui host_mask]
 *     0x03 CMD_SET_BENCH   : [A5 03 bench_flags] -> [5A 83 bench_flags]
 *                            (`bench_flags[0]` = CAN wired-AND + idle gate,
 *                             `bench_flags[1]` = BRAM `0x03` SPI flash responder,
 *                             `bench_flags[2]` = `uo_out_pad[0]` load/boot idle gate,
 *                             `bench_flags[3]` = 4-lane one-way inter-board harness,
 *                             `bench_flags[5:4]` = lane mux: 00 direct, 01 UART cross,
 *                                                  10 CAN shared wired-AND, 11 mute)
 *     0x04 CMD_READ_PINS   : [A5 04]
 *                            -> [5A 84 uo_out uio_out uio_oe ui_ext_sync bench_flags status]
 *     0x05 CMD_PULSE_MARKER: [A5 05 bench_flags]
 *                            -> [5A 85 bench_flags marker_seq]
 *                            (atomically updates `bench_cfg` and pulses Board A's
 *                             dedicated switch-marker output pin once for 64 clocks;
 *                             request bit 6 also holds the DUT in reset;
 *                             bit 7 selects a supervisor handoff, with flash
 *                             slot in bits [2:0] and lanes muted during reload)
 *     0x06 CMD_SET_LINK    : [A5 06 link_flags] -> [5A 86 link_flags]
 *                            (`link_flags[0]` = carry the four lanes over the one
 *                             existing wire each way, `lane_link.v`;
 *                             `link_flags[1]` = event log in the trace memory;
 *                             `link_flags[2]` = send lane 2 itself, not frames;
 *                             `link_flags[3]` = the wire carries lane 2 itself)
 *     0x07 CMD_LOG_STATUS  : [A5 07] -> [5A 87 good[23:0] bad[15:0] link_errors]
 *                            (exchange results since the last marker)
 *                            Log records, read with CMD_READ_TRACE while the chip
 *                            runs: `{time[31:0], marker, first_edge, good, bad,
 *                            peer_status[3:0]}`. A marker restarts the log.
 *     0x08 CMD_LIVE_B     : [A5 08] -> unsolicited status frames until reset
 *     0x09 CMD_LIVE_A     : [A5 09] -> [5A 89 time[31:0] overflow xor]
 *                            Select the live trace layout until SET_LINK.
 *                            Both live commands require link_flags[1].
 *     0x10 CMD_STAGE_PROG  : [A5 10 cnt_hi cnt_lo (word_hi word_lo)*cnt]
 *                            -> [5A 90 cnt_hi cnt_lo stage_crc_hi stage_crc_lo]
 *     0x11 CMD_STAGE_BANK  : [A5 11 bank_flags cnt_hi cnt_lo (word_hi word_lo)*cnt]
 *                            (`bank_flags[1:0]` = bank 0..3; `bank_flags[7]=1` clears other banks)
 *                            -> [5A 91 bank_id cnt_hi cnt_lo stage_crc_hi stage_crc_lo]
 *     0x12 CMD_STAGE_FLASH : [A5 12 addr_hi addr_lo cnt_hi cnt_lo (byte)*cnt]
 *                            -> [5A 92 cnt_hi cnt_lo flash_crc_hi flash_crc_lo]
 *     0x20 CMD_EXEC       : [A5 20 flags exp_crc_hi exp_crc_lo cap3 cap2 cap1 cap0]
 *                           -> [5A A0 status hw_crc_hi hw_crc_lo rle_hi rle_lo]
 *     0x30 CMD_READ_TRACE : [A5 30 start_hi start_lo cnt_hi cnt_lo]
 *                           -> [5A B0 cnt_hi cnt_lo (run_hi run_lo oe out uo)*cnt xor_cksum]
 *     0x40 CMD_SOFT_RESET : [A5 40 hold_rst] -> [5A C0 hold_rst]
 */

`default_nettype none

module host_bridge #(
    parameter integer CLKS_PER_BIT = 50,    // 50 MHz / 1,000,000 baud = 50 exact
    parameter integer PROG_DEPTH   = 4096,  // 4 banks x 1,024 x 16-bit words (4 DP16KDs)
    parameter integer TRACE_DEPTH  = 2048,  // 2048 x 40-bit RLE records (5 DP16KDs)
    parameter integer FLASH_ADDR_W = 14     // 16384-byte optional SPI flash BRAM
) (
    input  wire        clk,
    input  wire        sys_rst_n,

    // Onboard FT231X USB-UART
    input  wire        uart_rx,
    output wire        uart_tx,

    // Synchronized external 40-pin GPIO header dedicated inputs
    input  wire [7:0]  ui_ext_in,
    output wire [7:0]  ui_ext_sync_out,

    // Control + observation interface to `tt_um_2amlogic_protocol_emulator`
    output reg         dut_rst_n,
    output wire [7:0]  dut_ui_in,
    output wire        load_active_out,
    input  wire [7:0]  dut_uo_out,
    input  wire [7:0]  dut_uio_out,
    input  wire [7:0]  dut_uio_oe,

    // Optional FPGA-wrapper bench configuration & SPI-flash BRAM staging port
    output reg  [7:0]              bench_cfg,
    input  wire [3:0]              lane_a2b_mon,
    input  wire [3:0]              lane_b2a_mon,
    output reg  [3:0]              link_cfg,
    input  wire [3:0]              peer_status,
    input  wire                    link_error,
    output wire                    switch_marker_out,
    output reg                     supervisor_lane_hold,
    output reg                     flash_wr_en,
    output reg  [FLASH_ADDR_W-1:0] flash_wr_addr,
    output reg  [7:0]              flash_wr_data,

    // Live status flags for onboard LEDs and oscilloscope trigger probes
    output wire        bridge_busy,
    output wire        capture_active,
    output reg         capture_done,
    output reg         dut_in_run
);

  // =========================================================================
  // 1. 8N1 UART Receiver (2-FF input synchronizer + mid-bit sampling)
  // =========================================================================
  reg rx_meta, rx_sync;
  always @(posedge clk or negedge sys_rst_n) begin
    if (!sys_rst_n) begin
      rx_meta <= 1'b1;
      rx_sync <= 1'b1;
    end else begin
      rx_meta <= uart_rx;
      rx_sync <= rx_meta;
    end
  end

  localparam [1:0] RX_IDLE  = 2'd0,
                   RX_START = 2'd1,
                   RX_DATA  = 2'd2,
                   RX_STOP  = 2'd3;

  reg [1:0]  rx_state;
  reg [15:0] rx_clk_cnt;
  reg [2:0]  rx_bit_idx;
  reg [7:0]  rx_shift;
  reg [7:0]  rx_byte;
  reg        rx_valid;

  localparam [15:0] BIT_MAX  = CLKS_PER_BIT[15:0] - 16'd1;
  localparam [15:0] BIT_HALF = (CLKS_PER_BIT[15:0] >> 1) - 16'd1;

  always @(posedge clk or negedge sys_rst_n) begin
    if (!sys_rst_n) begin
      rx_state   <= RX_IDLE;
      rx_clk_cnt <= 16'd0;
      rx_bit_idx <= 3'd0;
      rx_shift   <= 8'h00;
      rx_byte    <= 8'h00;
      rx_valid   <= 1'b0;
    end else begin
      rx_valid <= 1'b0;
      case (rx_state)
        RX_IDLE: begin
          rx_clk_cnt <= 16'd0;
          rx_bit_idx <= 3'd0;
          if (!rx_sync) begin
            rx_state <= RX_START;
          end
        end
        RX_START: begin
          if (rx_clk_cnt == BIT_HALF) begin
            if (!rx_sync) begin
              rx_clk_cnt <= 16'd0;
              rx_state   <= RX_DATA;
            end else begin
              rx_state <= RX_IDLE;
            end
          end else begin
            rx_clk_cnt <= rx_clk_cnt + 16'd1;
          end
        end
        RX_DATA: begin
          if (rx_clk_cnt == BIT_MAX) begin
            rx_clk_cnt <= 16'd0;
            rx_shift   <= {rx_sync, rx_shift[7:1]};
            if (rx_bit_idx == 3'd7) begin
              rx_state <= RX_STOP;
            end else begin
              rx_bit_idx <= rx_bit_idx + 3'd1;
            end
          end else begin
            rx_clk_cnt <= rx_clk_cnt + 16'd1;
          end
        end
        RX_STOP: begin
          if (rx_clk_cnt == BIT_MAX) begin
            rx_clk_cnt <= 16'd0;
            rx_state   <= RX_IDLE;
            if (rx_sync) begin
              rx_byte  <= rx_shift;
              rx_valid <= 1'b1;
            end
          end else begin
            rx_clk_cnt <= rx_clk_cnt + 16'd1;
          end
        end
      endcase
    end
  end

  // =========================================================================
  // 2. 8N1 UART Transmitter
  // =========================================================================
  localparam [1:0] TX_IDLE  = 2'd0,
                   TX_START = 2'd1,
                   TX_DATA  = 2'd2,
                   TX_STOP  = 2'd3;

  reg [1:0]  tx_state;
  reg [15:0] tx_clk_cnt;
  reg [2:0]  tx_bit_idx;
  reg [7:0]  tx_shift;
  reg        tx_pin;

  reg        tx_req;
  reg [7:0]  tx_req_byte;
  wire       tx_ready = (tx_state == TX_IDLE) && !tx_req;

  assign uart_tx = tx_pin;

  always @(posedge clk or negedge sys_rst_n) begin
    if (!sys_rst_n) begin
      tx_state   <= TX_IDLE;
      tx_clk_cnt <= 16'd0;
      tx_bit_idx <= 3'd0;
      tx_shift   <= 8'h00;
      tx_pin     <= 1'b1;
    end else begin
      case (tx_state)
        TX_IDLE: begin
          tx_pin     <= 1'b1;
          tx_clk_cnt <= 16'd0;
          tx_bit_idx <= 3'd0;
          if (tx_req) begin
            tx_shift <= tx_req_byte;
            tx_pin   <= 1'b0;
            tx_state <= TX_START;
          end
        end
        TX_START: begin
          tx_pin <= 1'b0;
          if (tx_clk_cnt == BIT_MAX) begin
            tx_clk_cnt <= 16'd0;
            tx_pin     <= tx_shift[0];
            tx_state   <= TX_DATA;
          end else begin
            tx_clk_cnt <= tx_clk_cnt + 16'd1;
          end
        end
        TX_DATA: begin
          tx_pin <= tx_shift[tx_bit_idx];
          if (tx_clk_cnt == BIT_MAX) begin
            tx_clk_cnt <= 16'd0;
            if (tx_bit_idx == 3'd7) begin
              tx_pin   <= 1'b1;
              tx_state <= TX_STOP;
            end else begin
              tx_bit_idx <= tx_bit_idx + 3'd1;
            end
          end else begin
            tx_clk_cnt <= tx_clk_cnt + 16'd1;
          end
        end
        TX_STOP: begin
          tx_pin <= 1'b1;
          if (tx_clk_cnt == BIT_MAX) begin
            tx_clk_cnt <= 16'd0;
            tx_state   <= TX_IDLE;
          end else begin
            tx_clk_cnt <= tx_clk_cnt + 16'd1;
          end
        end
      endcase
    end
  end

  // =========================================================================
  // 3. Synchronized External `ui_ext_in` & CRC-16/XMODEM Helper
  // =========================================================================
  reg [7:0] ui_ext_meta, ui_ext_sync;
  always @(posedge clk or negedge sys_rst_n) begin
    if (!sys_rst_n) begin
      ui_ext_meta <= 8'h00;
      ui_ext_sync <= 8'h00;
    end else begin
      ui_ext_meta <= ui_ext_in;
      ui_ext_sync <= ui_ext_meta;
    end
  end

  function [15:0] crc16_byte;
    input [15:0] crc_in;
    input [7:0]  data;
    integer i;
    reg [15:0] c;
    begin
      c = crc_in;
      for (i = 7; i >= 0; i = i - 1) begin
        c = {c[14:0], 1'b0} ^ ((c[15] ^ data[i]) ? 16'h1021 : 16'h0000);
      end
      crc16_byte = c;
    end
  endfunction

  // 4. Program staging BRAM: 4 banks of PROG_DEPTH/4 words (1,024 or 256), as PING
  //    reports, and the 2048 x 40-bit RLE trace BRAM (5 DP16KDs)
  localparam integer BANK_AW = (PROG_DEPTH >= 4096) ? 10 : 8;
  localparam [BANK_AW-1:0] BANK_ADDR_0 = 0, BANK_ADDR_1 = 1, BANK_ADDR_2 = 2;
  reg [15:0] prog_ram [0:PROG_DEPTH-1];
  reg        prog_we;
  reg [11:0] prog_wr_addr;
  reg [15:0] prog_wr_data;
  reg [11:0] prog_rd_addr;
  reg [15:0] prog_rd_data;

  always @(posedge clk) begin
    if (prog_we) begin
      prog_ram[prog_wr_addr] <= prog_wr_data;
    end
    prog_rd_data <= prog_ram[prog_rd_addr];
  end

  reg [39:0] trace_ram [0:TRACE_DEPTH-1];
  reg        trace_we;
  reg [10:0] trace_wr_addr;
  reg [39:0] trace_wr_data;
  reg [10:0] trace_rd_addr;
  reg [39:0] trace_rd_data;

  always @(posedge clk) begin
    if (trace_we) begin
      trace_ram[trace_wr_addr] <= trace_wr_data;
    end
    trace_rd_data <= trace_ram[trace_rd_addr];
  end

  // =========================================================================
  // 5. Command Parser, Multi-Bank Serial Loader & RLE Capture FSM
  // =========================================================================
  localparam [7:0] SYNC_REQ         = 8'hA5,
                   SYNC_RSP         = 8'h5A,
                   CMD_PING         = 8'h01,
                   CMD_SET_CFG      = 8'h02,
                   CMD_SET_BENCH    = 8'h03,
                   CMD_READ_PINS    = 8'h04,
                   CMD_PULSE_MARKER = 8'h05,
                   CMD_SET_LINK     = 8'h06,
                   CMD_LOG_STATUS   = 8'h07,
                   CMD_LIVE_B       = 8'h08,
                   CMD_LIVE_A       = 8'h09,
                   CMD_STAGE_PROG   = 8'h10,
                   CMD_STAGE_BANK   = 8'h11,
                   CMD_STAGE_FLASH  = 8'h12,
                   CMD_EXEC         = 8'h20,
                   CMD_READ_TRACE   = 8'h30,
                   CMD_SOFT_RESET   = 8'h40;

  localparam [4:0]
      ST_WAIT_SYNC     = 5'd0,
      ST_WAIT_CMD      = 5'd1,
      ST_CFG_RX        = 5'd2,
      ST_STAGE_BANK_ID = 5'd3,
      ST_STAGE_HDR     = 5'd4,
      ST_STAGE_WORDS   = 5'd5,
      ST_EXEC_HDR      = 5'd6,
      ST_EXEC_RST      = 5'd7,
      ST_EXEC_BOOT_SMP = 5'd8,
      ST_EXEC_MODE_SMP = 5'd9,
      ST_EXEC_SHIFT    = 5'd10,
      ST_EXEC_CRC_LO   = 5'd11,
      ST_EXEC_CRC_HI   = 5'd12,
      ST_EXEC_DROP_MD  = 5'd13,
      ST_EXEC_CAPTURE  = 5'd14,
      ST_EXEC_FLUSH    = 5'd15,
      ST_TRACE_HDR     = 5'd16,
      ST_TRACE_TX_HDR  = 5'd17,
      ST_TRACE_RD_WAIT = 5'd18,
      ST_TRACE_RD_LAT  = 5'd19,
      ST_TRACE_TX_REC  = 5'd20,
      ST_TRACE_TX_CKS  = 5'd21,
      ST_SRST_RX       = 5'd22,
      ST_TX_BUF        = 5'd23,
      ST_BENCH_RX      = 5'd24,
      ST_FLASH_HDR     = 5'd25,
      ST_FLASH_BYTES   = 5'd26,
      ST_MARKER_RX     = 5'd27,
      ST_LINK_RX       = 5'd28;

  reg [4:0]  state;

  // Configuration registers
  reg [7:0]  load_ui_cfg;
  reg [7:0]  run_ui_cfg;
  reg [7:0]  ui_host_mask;

  // Multi-bank staged program metadata (`0..1024` words per bank `0..3`)
  reg [10:0]  bank_len_0, bank_len_1, bank_len_2, bank_len_3;
  reg        stage_is_bank_cmd;
  reg [1:0]  stage_bank_sel;
  reg [10:0]  staged_len;
  reg [15:0] staged_crc;
  reg [10:0]  stage_idx;
  reg        stage_half;
  reg [7:0]  stage_hi_byte;
  (* fsm_encoding = "none" *) reg [2:0] hdr_idx;

  // Flash BRAM staging registers (`CMD_STAGE_FLASH`)
  (* fsm_encoding = "none" *) reg [1:0] flash_hdr_idx;
  reg [FLASH_ADDR_W-1:0] flash_cur_addr;
  reg [15:0]             flash_rem_bytes;
  reg [15:0]             flash_total_bytes;

  // Exec parameters & multi-bank load-phase state
  reg [7:0]  exec_flags;
  reg [15:0] exec_exp_crc;
  reg [31:0] exec_cap_cycles;
  reg [3:0]  rst_cnt;
  reg        load_mode_active;
  reg        load_drop_cycle;
  reg [1:0]  load_bank;
  reg        first_bank_crc;
  reg        dut_serial_bit;
  reg        dut_crc_hi_sel;
  reg [10:0]  load_word_idx;
  reg [3:0]  load_bit_idx;
  reg [15:0] load_shift_word;
  reg [7:0]  cur_crc_lo;
  reg [15:0] hw_crc;
  reg        crc_match_flag;
  reg        crc_abort_flag;
  reg        ran_flag;

  // Switch-marker pulse generator (64 clocks = 1.28 us @ 50 MHz, logic-analyzer only)
  reg [6:0]   marker_cnt;
  reg [7:0]   marker_seq;
  assign switch_marker_out = (marker_cnt != 7'd0);
  reg supervisor_flash_seen;
  wire supervisor_flash_selected = dut_uio_oe[0] && !dut_uio_out[0];

  always @(posedge clk) begin
    if (!sys_rst_n) begin
      supervisor_lane_hold  <= 1'b0;
      supervisor_flash_seen <= 1'b0;
    end else if (rx_valid && state == ST_MARKER_RX) begin
      supervisor_lane_hold  <= rx_byte[7] && (rx_byte[2:0] != 3'd0);
      supervisor_flash_seen <= 1'b0;
    end else if (supervisor_lane_hold) begin
      // The supervisor stops the old sender before selecting flash and
      // starts the new one only after deselecting it and verifying the CRC.
      if (supervisor_flash_selected)
        supervisor_flash_seen <= 1'b1;
      else if (supervisor_flash_seen)
        supervisor_lane_hold <= 1'b0;
    end
  end

  // RLE capture state: in default mode (`bench_cfg[3] == 0`), captures raw
  // `{dut_uio_oe, dut_uio_out, dut_uo_out}`. In 4-lane one-way inter-board mode
  // (`bench_cfg[3] == 1`), simultaneously captures all 4 outgoing `A->B` lanes,
  // all 4 incoming `B->A` lanes, `dut_uio_oe[7:4]`, `dut_uio_out[7:4]`, the
  // switch-marker pulse, active lane mux, and `dut_uo_out[3:0]`.
  wire [23:0] dut_pins = bench_cfg[3]
      ? {lane_a2b_mon, lane_b2a_mon, dut_uio_oe[7:4], dut_uio_out[7:4],
         switch_marker_out, bench_cfg[5:4], 1'b0, dut_uo_out[3:0]}
      : {dut_uio_oe, dut_uio_out, dut_uo_out};
  reg         cap_first;
  reg [31:0]  cap_idx;
  reg [23:0]  rle_val;
  reg [15:0]  rle_run;
  reg [11:0]  trace_count;
  reg         trace_overflow;

  // -------------------------------------------------------------------------
  // Event log (`link_cfg[1]`): one clock for every time of a protocol switch
  // -------------------------------------------------------------------------
  wire        log_en = link_cfg[1];
  reg  [31:0] log_time;
  reg  [3:0]  log_lanes_q, log_status_q;
  reg  [1:0]  log_uo_q;
  reg         log_first_armed, log_good_armed, log_bad_armed, log_marker_q;
  reg  [23:0] log_good_cnt;
  reg  [15:0] log_bad_cnt;
  reg  [7:0]  log_err_cnt;
  wire log_marker = switch_marker_out && !log_marker_q;
  wire log_first  = log_first_armed && dut_in_run && (lane_a2b_mon != log_lanes_q);
  wire log_good_p = dut_in_run && dut_uo_out[1] && !log_uo_q[1];
  wire log_bad_p  = dut_in_run && dut_uo_out[0] && !log_uo_q[0];
  wire log_stat   = (peer_status != log_status_q);
  wire log_event  = log_en && (log_marker || log_first || log_stat ||
                               (log_good_p && log_good_armed) || (log_bad_p && log_bad_armed));

  // Live A uses the same event RAM and READ_TRACE cursor. Keep both sets of
  // lanes through the first good reply (at most half the RAM), reserving
  // space for the normal event log and a time sample each half-wrap.
  reg live_a, live_b;
  reg [3:0] return_q;
  always @(posedge clk) return_q <= lane_b2a_mon;
  wire live_edge = dut_in_run && (lane_a2b_mon != log_lanes_q || lane_b2a_mon != return_q);
  wire live_sample = live_a && log_en && ((log_time[22:0] == 0) ||
                     (trace_count < 1024 && log_good_cnt == 0 && live_edge));

  // B sends a heartbeat every 2^19 clocks (~10.5 ms) and timestamps each
  // status change and falling flash /CS. ACCEPT and /CS can be only a few
  // clocks apart, even during a heartbeat. Queue both behind the UART.
  wire [3:0] b_status = dut_uo_out[3:0];
  wire b_flash = dut_uio_oe[0] && !dut_uio_out[0];
  reg [4:0] b_prev;
  reg [36:0] b_head, b_tail;
  reg [1:0] b_pending;
  reg [7:0] b_seq;
  reg b_lost;
  wire b_push = (b_prev[3:0] != b_status) || (b_flash && !b_prev[4]);
  wire [36:0] b_sample = {log_time, b_flash && !b_prev[4], b_status};
  wire b_beat = b_pending == 0;
  wire b_send = live_b && state == ST_WAIT_SYNC && (!b_beat || log_time[18:0] == 0);
  wire b_pop = b_send && !b_beat;
  wire [31:0] b_time = b_beat ? log_time : b_head[36:5];
  wire [7:0] b_flags = {!dut_in_run, b_lost, b_beat, b_beat ? {1'b0, b_status} : b_head[4:0]};
  always @(posedge clk) begin
    b_prev <= {b_flash, b_status};
    if (!sys_rst_n || !live_b) begin
      b_pending <= 0;
      b_seq <= 0;
      b_lost <= 0;
    end else begin
      if (b_send) b_seq <= b_seq + 1'b1;
      if (b_pop) b_head <= b_tail;
      if (b_push) begin
        if (b_pending == 0 || (b_pending == 1 && b_pop)) b_head <= b_sample;
        else b_tail <= b_sample;
      end
      if (b_pop && !b_push) b_pending <= b_pending - 1'b1;
      if (b_push && !b_pop) begin
        if (b_pending == 2) b_lost <= 1;
        else b_pending <= b_pending + 1'b1;
      end
    end
  end

  always @(posedge clk) begin
    if (!sys_rst_n || !log_en) begin
      log_time        <= 32'd0;
      log_lanes_q     <= 4'hf;
      log_status_q    <= 4'h0;
      log_uo_q        <= 2'b00;
      log_marker_q    <= 1'b0;
      log_first_armed <= 1'b0;
      log_good_armed  <= 1'b0;
      log_bad_armed   <= 1'b0;
      log_good_cnt    <= 24'd0;
      log_bad_cnt     <= 16'd0;
      log_err_cnt     <= 8'd0;
    end else begin
      log_time     <= log_time + 32'd1;
      log_lanes_q  <= lane_a2b_mon;
      log_status_q <= peer_status;
      log_uo_q     <= dut_in_run ? dut_uo_out[1:0] : 2'b00;
      log_marker_q <= switch_marker_out;
      // Only the first result after a change is logged; all are counted.
      if (log_first) log_first_armed <= 1'b0;
      if (log_good_p) begin
        log_good_armed <= 1'b0;
        log_bad_armed  <= 1'b1;
        if (!(&log_good_cnt)) log_good_cnt <= log_good_cnt + 24'd1;
      end
      if (log_bad_p) begin
        log_bad_armed  <= 1'b0;
        log_good_armed <= 1'b1;
        if (!(&log_bad_cnt)) log_bad_cnt <= log_bad_cnt + 16'd1;
      end
      if (link_error && !(&log_err_cnt)) log_err_cnt <= log_err_cnt + 8'd1;
      if (log_stat) log_good_armed <= 1'b1;
      if (log_marker) begin
        log_first_armed <= 1'b1;
        log_good_armed  <= 1'b1;
        log_bad_armed   <= 1'b1;
        log_good_cnt    <= 24'd0;
        log_bad_cnt     <= 16'd0;
        log_err_cnt     <= 8'd0;
      end
    end
  end

  // Read-trace streaming state
  reg [11:0]  tr_start;
  reg [11:0]  tr_rem;
  reg [11:0]  tr_req_cnt;
  reg [39:0]  tr_entry_buf;
  reg [2:0]   tr_byte_idx;
  reg [7:0]   tr_cksum;

  // Generic short response buffer (up to 8 bytes)
  reg [7:0]   rsp_buf [0:7];
  reg [3:0]   rsp_len;
  reg [3:0]   rsp_idx;

  wire exec_serial_load = exec_flags[0];
  wire exec_check_crc   = exec_flags[1];
  wire exec_run_cap     = exec_flags[2];
  wire exec_hold_rst    = exec_flags[3];

  // First non-empty bank selector (`0..3`) & next non-empty bank after `load_bank`
  wire any_bank_staged = (bank_len_0 != 11'd0) || (bank_len_1 != 11'd0) ||
                         (bank_len_2 != 11'd0) || (bank_len_3 != 11'd0);
  wire [1:0] first_nonempty_bank = (bank_len_0 != 11'd0) ? 2'd0 :
                                   (bank_len_1 != 11'd0) ? 2'd1 :
                                   (bank_len_2 != 11'd0) ? 2'd2 :
                                                          2'd3;

  reg        has_next_bank;
  reg [1:0]  next_bank;
  reg [10:0]  cur_bank_len;
  always @(*) begin
    case (load_bank)
      2'd0: begin
        cur_bank_len  = bank_len_0;
        has_next_bank = (bank_len_1 != 11'd0) || (bank_len_2 != 11'd0) || (bank_len_3 != 11'd0);
        next_bank     = (bank_len_1 != 11'd0) ? 2'd1 :
                        (bank_len_2 != 11'd0) ? 2'd2 : 2'd3;
      end
      2'd1: begin
        cur_bank_len  = bank_len_1;
        has_next_bank = (bank_len_2 != 11'd0) || (bank_len_3 != 11'd0);
        next_bank     = (bank_len_2 != 11'd0) ? 2'd2 : 2'd3;
      end
      2'd2: begin
        cur_bank_len  = bank_len_2;
        has_next_bank = (bank_len_3 != 11'd0);
        next_bank     = 2'd3;
      end
      default: begin
        cur_bank_len  = bank_len_3;
        has_next_bank = 1'b0;
        next_bank     = 2'd3;
      end
    endcase
  end

  wire [7:0] merged_run_ui = (run_ui_cfg & ui_host_mask) | (ui_ext_sync & ~ui_host_mask);
  // During MODE=1 serial load, ui_in[3:2] carries DR 0027's SRAM bank selector `load_bank`.
  assign dut_ui_in = load_mode_active ? {1'b1, load_ui_cfg[6:4], load_bank, dut_crc_hi_sel, dut_serial_bit} :
                     load_drop_cycle  ? {1'b0, merged_run_ui[6:0]} :
                                        merged_run_ui;

  assign ui_ext_sync_out = ui_ext_sync;
  assign load_active_out = load_mode_active;
  assign capture_active  = (state == ST_EXEC_CAPTURE);
  assign bridge_busy    = (state != ST_WAIT_SYNC) && (state != ST_WAIT_CMD);

  wire [15:0] next_staged_crc = crc16_byte(staged_crc, rx_byte);
  wire [11:0] trace_count_inc = trace_count + 12'd1;
  wire [11:0] tr_req_raw      = {tr_req_cnt[11:8], rx_byte};
  wire [11:0] tr_avail        = (tr_start >= trace_count) ? 12'd0 : (trace_count - tr_start);
  wire [11:0] tr_eff_cnt      = (tr_req_raw > tr_avail)   ? tr_avail : tr_req_raw;

  // Fold per-bank hardware PM_CRCs: for a single loaded bank, `folded_hw_crc`
  // equals that bank's 16-bit `PM_CRC` directly; for >= 2 loaded banks, each
  // subsequent bank's `PM_CRC` is folded big-endian via CRC-16/XMODEM.
  wire [15:0] bank_hw_crc    = {dut_uo_out, cur_crc_lo};
  wire [15:0] folded_step_hi = crc16_byte(hw_crc, dut_uo_out);
  wire [15:0] folded_step_lo = crc16_byte(folded_step_hi, cur_crc_lo);
  wire [15:0] folded_hw_crc  = first_bank_crc ? bank_hw_crc : folded_step_lo;
  wire        final_crc_ok   = (folded_hw_crc == exec_exp_crc);

  wire [7:0] bridge_status_byte = {
      3'b000,
      capture_done,
      crc_abort_flag,
      trace_overflow,
      ran_flag,
      crc_match_flag
  };

  reg [7:0] tr_cur_byte;
  always @(*) begin
    case (tr_byte_idx)
      3'd0:    tr_cur_byte = tr_entry_buf[39:32];
      3'd1:    tr_cur_byte = tr_entry_buf[31:24];
      3'd2:    tr_cur_byte = tr_entry_buf[23:16];
      3'd3:    tr_cur_byte = tr_entry_buf[15:8];
      default: tr_cur_byte = tr_entry_buf[7:0];
    endcase
  end

  always @(posedge clk or negedge sys_rst_n) begin
    if (!sys_rst_n) begin
      state             <= ST_WAIT_SYNC;
      dut_rst_n         <= 1'b0;
      dut_in_run        <= 1'b0;
      capture_done      <= 1'b0;
      load_ui_cfg       <= 8'h00;
      run_ui_cfg        <= 8'h00;
      ui_host_mask      <= 8'hFF;
      bench_cfg         <= 8'h00;
      link_cfg          <= 4'h0;
      live_a            <= 1'b0;
      live_b            <= 1'b0;
      marker_cnt        <= 7'd0;
      marker_seq        <= 8'd0;
      flash_wr_en       <= 1'b0;
      flash_wr_addr     <= {FLASH_ADDR_W{1'b0}};
      flash_wr_data     <= 8'h00;
      flash_cur_addr    <= {FLASH_ADDR_W{1'b0}};
      flash_rem_bytes   <= 16'd0;
      flash_total_bytes <= 16'd0;
      bank_len_0        <= 11'd0;
      bank_len_1        <= 11'd0;
      bank_len_2        <= 11'd0;
      bank_len_3        <= 11'd0;
      stage_is_bank_cmd <= 1'b0;
      stage_bank_sel    <= 2'd0;
      staged_len        <= 11'd0;
      staged_crc        <= 16'h0000;
      stage_idx         <= 11'd0;
      stage_half        <= 1'b0;
      stage_hi_byte     <= 8'h00;
      hdr_idx           <= 3'd0;
      flash_hdr_idx     <= 2'd0;
      exec_flags        <= 8'h00;
      exec_exp_crc      <= 16'h0000;
      exec_cap_cycles   <= 32'd0;
      rst_cnt           <= 4'd0;
      load_mode_active  <= 1'b0;
      load_drop_cycle   <= 1'b0;
      load_bank         <= 2'd0;
      first_bank_crc    <= 1'b1;
      dut_serial_bit    <= 1'b0;
      dut_crc_hi_sel    <= 1'b0;
      load_word_idx     <= 11'd0;
      load_bit_idx      <= 4'd0;
      load_shift_word   <= 16'h0000;
      cur_crc_lo        <= 8'h00;
      hw_crc            <= 16'h0000;
      crc_match_flag    <= 1'b0;
      crc_abort_flag    <= 1'b0;
      ran_flag          <= 1'b0;
      cap_first         <= 1'b0;
      cap_idx           <= 32'd0;
      rle_val           <= 24'h000000;
      rle_run           <= 16'd0;
      trace_count       <= 12'd0;
      trace_overflow    <= 1'b0;
      tr_start          <= 12'd0;
      tr_rem            <= 12'd0;
      tr_req_cnt        <= 12'd0;
      tr_entry_buf      <= 40'd0;
      tr_byte_idx       <= 3'd0;
      tr_cksum          <= 8'h00;
      rsp_len           <= 4'd0;
      rsp_idx           <= 4'd0;
      tx_req            <= 1'b0;
      tx_req_byte       <= 8'h00;
      prog_we           <= 1'b0;
      prog_wr_addr      <= 12'd0;
      prog_wr_data      <= 16'h0000;
      prog_rd_addr      <= 12'd0;
      trace_we          <= 1'b0;
      trace_wr_addr     <= 11'd0;
      trace_wr_data     <= 40'd0;
      trace_rd_addr     <= 11'd0;
    end else begin
      tx_req      <= 1'b0;
      prog_we     <= 1'b0;
      trace_we    <= 1'b0;
      flash_wr_en <= 1'b0;
      if (marker_cnt != 7'd0) begin
        marker_cnt <= marker_cnt - 7'd1;
      end

      if (log_event || live_sample) begin
        if (log_marker) begin
          trace_overflow <= 1'b0;
        end
        if (log_marker || trace_count < TRACE_DEPTH[11:0]) begin
          trace_we      <= 1'b1;
          trace_wr_addr <= log_marker ? 11'd0 : trace_count[10:0];
          trace_wr_data <= live_a ?
              {log_time[23:0], log_marker, log_first, log_good_p, log_bad_p, peer_status, lane_a2b_mon, lane_b2a_mon} :
              {log_time, log_marker, log_first, log_good_p, log_bad_p, peer_status};
          trace_count   <= log_marker ? 12'd1 : trace_count_inc;
        end else begin
          trace_overflow <= 1'b1;
        end
      end

      case (state)
        // -------------------------------------------------------------------
        // Idle & Command Dispatch
        // -------------------------------------------------------------------
        ST_WAIT_SYNC: begin
          if (b_send) begin
            rsp_buf[0] <= 8'hB5;
            rsp_buf[1] <= b_seq;
            rsp_buf[2] <= b_time[31:24];
            rsp_buf[3] <= b_time[23:16];
            rsp_buf[4] <= b_time[15:8];
            rsp_buf[5] <= b_time[7:0];
            rsp_buf[6] <= b_flags;
            rsp_buf[7] <= 8'hB5 ^ b_seq ^ b_time[31:24] ^ b_time[23:16] ^
                          b_time[15:8] ^ b_time[7:0] ^ b_flags;
            rsp_len <= 4'd8;
            rsp_idx <= 4'd0;
            state <= ST_TX_BUF;
          end else if (!live_b && rx_valid && (rx_byte == SYNC_REQ)) begin
            state <= ST_WAIT_CMD;
          end
        end

        ST_WAIT_CMD: begin
          if (rx_valid) begin
            hdr_idx <= 3'd0;
            case (rx_byte)
              CMD_PING: begin
                rsp_buf[0] <= SYNC_RSP;
                rsp_buf[1] <= 8'h81;
                rsp_buf[2] <= "I";
                rsp_buf[3] <= "C";
                rsp_buf[4] <= "P";
                rsp_buf[5] <= "2";
                // ICP2 v3 guarantees 16 KiB staging. Legacy v2 has 4 KiB.
                rsp_buf[6] <= (FLASH_ADDR_W == 14) ? 8'h03 : 8'h02;
                // Bit 5 advertises the one-way lanes and atomic marker.
                // Bit 6 advertises four full 1,024-word program banks.
                rsp_buf[7] <= bridge_status_byte | ((PROG_DEPTH >= 4096) ? 8'h60 : 8'h20);
                rsp_len    <= 4'd8;
                rsp_idx    <= 4'd0;
                state      <= ST_TX_BUF;
              end
              CMD_SET_CFG: begin
                state <= ST_CFG_RX;
              end
              CMD_SET_BENCH: begin
                state <= ST_BENCH_RX;
              end
              CMD_READ_PINS: begin
                rsp_buf[0] <= SYNC_RSP;
                rsp_buf[1] <= 8'h84;
                rsp_buf[2] <= dut_uo_out;
                rsp_buf[3] <= dut_uio_out;
                rsp_buf[4] <= dut_uio_oe;
                rsp_buf[5] <= ui_ext_sync;
                rsp_buf[6] <= bench_cfg;
                rsp_buf[7] <= bridge_status_byte;
                rsp_len    <= 4'd8;
                rsp_idx    <= 4'd0;
                state      <= ST_TX_BUF;
              end
              CMD_PULSE_MARKER: begin
                state <= ST_MARKER_RX;
              end
              CMD_SET_LINK: begin
                state <= ST_LINK_RX;
              end
              CMD_LIVE_B: begin
                live_b <= log_en;
                state <= ST_WAIT_SYNC;
              end
              CMD_LIVE_A: begin
                live_a <= log_en;
                rsp_buf[0] <= SYNC_RSP;
                rsp_buf[1] <= 8'h89;
                rsp_buf[2] <= log_time[31:24];
                rsp_buf[3] <= log_time[23:16];
                rsp_buf[4] <= log_time[15:8];
                rsp_buf[5] <= log_time[7:0];
                rsp_buf[6] <= {6'd0, !log_en, trace_overflow};
                rsp_buf[7] <= SYNC_RSP ^ 8'h89 ^ log_time[31:24] ^ log_time[23:16] ^
                              log_time[15:8] ^ log_time[7:0] ^ {6'd0, !log_en, trace_overflow};
                rsp_len <= 4'd8;
                rsp_idx <= 4'd0;
                state <= ST_TX_BUF;
              end
              CMD_LOG_STATUS: begin
                rsp_buf[0] <= SYNC_RSP;
                rsp_buf[1] <= 8'h87;
                rsp_buf[2] <= log_good_cnt[23:16];
                rsp_buf[3] <= log_good_cnt[15:8];
                rsp_buf[4] <= log_good_cnt[7:0];
                rsp_buf[5] <= log_bad_cnt[15:8];
                rsp_buf[6] <= log_bad_cnt[7:0];
                rsp_buf[7] <= log_err_cnt;
                rsp_len    <= 4'd8;
                rsp_idx    <= 4'd0;
                state      <= ST_TX_BUF;
              end
              CMD_STAGE_PROG: begin
                stage_is_bank_cmd <= 1'b0;
                stage_bank_sel    <= 2'd0;
                bank_len_1        <= 11'd0;
                bank_len_2        <= 11'd0;
                bank_len_3        <= 11'd0;
                state             <= ST_STAGE_HDR;
              end
              CMD_STAGE_BANK: begin
                stage_is_bank_cmd <= 1'b1;
                state             <= ST_STAGE_BANK_ID;
              end
              CMD_STAGE_FLASH: begin
                flash_hdr_idx <= 2'd0;
                state         <= ST_FLASH_HDR;
              end
              CMD_EXEC: begin
                state <= ST_EXEC_HDR;
              end
              CMD_READ_TRACE: begin
                state <= ST_TRACE_HDR;
              end
              CMD_SOFT_RESET: begin
                state <= ST_SRST_RX;
              end
              SYNC_REQ: begin
                state <= ST_WAIT_CMD;
              end
              default: begin
                state <= ST_WAIT_SYNC;
              end
            endcase
          end
        end

        // -------------------------------------------------------------------
        // CMD_SET_CFG: [load_ui, run_ui, host_mask]
        // -------------------------------------------------------------------
        ST_CFG_RX: begin
          if (rx_valid) begin
            case (hdr_idx)
              3'd0: begin
                load_ui_cfg <= rx_byte;
                hdr_idx     <= 3'd1;
              end
              3'd1: begin
                run_ui_cfg <= rx_byte;
                hdr_idx    <= 3'd2;
              end
              default: begin
                ui_host_mask <= rx_byte;
                rsp_buf[0]   <= SYNC_RSP;
                rsp_buf[1]   <= 8'h82;
                rsp_buf[2]   <= load_ui_cfg;
                rsp_buf[3]   <= run_ui_cfg;
                rsp_buf[4]   <= rx_byte;
                rsp_len      <= 4'd5;
                rsp_idx      <= 4'd0;
                state        <= ST_TX_BUF;
              end
            endcase
          end
        end

        // -------------------------------------------------------------------
        // CMD_SET_BENCH (`0x03`): [bench_flags]
        // -------------------------------------------------------------------
        ST_BENCH_RX: begin
          if (rx_valid) begin
            bench_cfg  <= rx_byte;
            rsp_buf[0] <= SYNC_RSP;
            rsp_buf[1] <= 8'h83;
            rsp_buf[2] <= rx_byte;
            rsp_len    <= 4'd3;
            rsp_idx    <= 4'd0;
            state      <= ST_TX_BUF;
          end
        end

        // -------------------------------------------------------------------
        // CMD_SET_LINK (`0x06`): [link_flags]
        // -------------------------------------------------------------------
        ST_LINK_RX: begin
          if (rx_valid) begin
            live_a      <= 1'b0;
            link_cfg    <= rx_byte[3:0];
            trace_count <= 12'd0;
            rsp_buf[0]  <= SYNC_RSP;
            rsp_buf[1]  <= 8'h86;
            rsp_buf[2]  <= {4'd0, rx_byte[3:0]};
            rsp_len     <= 4'd3;
            rsp_idx     <= 4'd0;
            state       <= ST_TX_BUF;
          end
        end

        // -------------------------------------------------------------------
        // CMD_PULSE_MARKER (`0x05`): [bench_flags] -> [5A 85 bench_flags seq]
        // -------------------------------------------------------------------
        ST_MARKER_RX: begin
          if (rx_valid) begin
            bench_cfg <= rx_byte[7] ? (rx_byte & 8'h38) : (rx_byte & 8'h3F);
            // Dispatch and mute the old sender on the marker edge. Bits
            // [2:0] are a director slot only in supervisor mode.
            if (rx_byte[7]) begin
              run_ui_cfg[4:0] <= {~run_ui_cfg[4], 1'b0, rx_byte[2:0]};
            end else if (rx_byte[6]) begin
              dut_rst_n  <= 1'b0;
              dut_in_run <= 1'b0;
            end
            marker_cnt <= 7'd64;
            marker_seq <= marker_seq + 8'd1;
            rsp_buf[0] <= SYNC_RSP;
            rsp_buf[1] <= 8'h85;
            rsp_buf[2] <= rx_byte;
            rsp_buf[3] <= marker_seq + 8'd1;
            rsp_len    <= 4'd4;
            rsp_idx    <= 4'd0;
            state      <= ST_TX_BUF;
          end
        end

        // -------------------------------------------------------------------
        // CMD_STAGE_FLASH (`0x12`): [addr_hi, addr_lo, cnt_hi, cnt_lo, bytes...]
        // -------------------------------------------------------------------
        ST_FLASH_HDR: begin
          if (rx_valid) begin
            case (flash_hdr_idx)
              2'd0: begin
                flash_cur_addr[FLASH_ADDR_W-1:8] <= rx_byte[FLASH_ADDR_W-9:0];
                flash_hdr_idx                    <= 2'd1;
              end
              2'd1: begin
                flash_cur_addr[7:0] <= rx_byte;
                flash_hdr_idx       <= 2'd2;
              end
              2'd2: begin
                flash_total_bytes[15:8] <= rx_byte;
                flash_hdr_idx           <= 2'd3;
              end
              default: begin
                flash_total_bytes[7:0] <= rx_byte;
                flash_rem_bytes        <= {flash_total_bytes[15:8], rx_byte};
                staged_crc             <= 16'h0000;
                if ({flash_total_bytes[15:8], rx_byte} == 16'd0) begin
                  rsp_buf[0] <= SYNC_RSP;
                  rsp_buf[1] <= 8'h92;
                  rsp_buf[2] <= 8'h00;
                  rsp_buf[3] <= 8'h00;
                  rsp_buf[4] <= 8'h00;
                  rsp_buf[5] <= 8'h00;
                  rsp_len    <= 4'd6;
                  rsp_idx    <= 4'd0;
                  state      <= ST_TX_BUF;
                end else begin
                  state <= ST_FLASH_BYTES;
                end
              end
            endcase
          end
        end

        ST_FLASH_BYTES: begin
          if (rx_valid) begin
            flash_wr_en   <= 1'b1;
            flash_wr_addr <= flash_cur_addr;
            flash_wr_data <= rx_byte;
            staged_crc    <= next_staged_crc;
            if (flash_rem_bytes <= 16'd1) begin
              rsp_buf[0] <= SYNC_RSP;
              rsp_buf[1] <= 8'h92;
              rsp_buf[2] <= flash_total_bytes[15:8];
              rsp_buf[3] <= flash_total_bytes[7:0];
              rsp_buf[4] <= next_staged_crc[15:8];
              rsp_buf[5] <= next_staged_crc[7:0];
              rsp_len    <= 4'd6;
              rsp_idx    <= 4'd0;
              state      <= ST_TX_BUF;
            end else begin
              flash_cur_addr  <= flash_cur_addr + {{(FLASH_ADDR_W-1){1'b0}}, 1'b1};
              flash_rem_bytes <= flash_rem_bytes - 16'd1;
            end
          end
        end

        // -------------------------------------------------------------------
        // CMD_STAGE_PROG (`0x10`) & CMD_STAGE_BANK (`0x11`)
        // -------------------------------------------------------------------
        ST_STAGE_BANK_ID: begin
          if (rx_valid) begin
            stage_bank_sel <= rx_byte[1:0];
            if (rx_byte[7]) begin
              bank_len_0 <= 11'd0;
              bank_len_1 <= 11'd0;
              bank_len_2 <= 11'd0;
              bank_len_3 <= 11'd0;
            end
            hdr_idx <= 3'd0;
            state   <= ST_STAGE_HDR;
          end
        end

        ST_STAGE_HDR: begin
          if (rx_valid) begin
            if (hdr_idx == 3'd0) begin
              staged_len[10:8] <= rx_byte[2:0];
              hdr_idx       <= 3'd1;
            end else begin
              staged_len[7:0] <= rx_byte;
              staged_crc      <= 16'h0000;
              stage_idx       <= 11'd0;
              stage_half      <= 1'b0;
              case (stage_bank_sel)
                2'd0: bank_len_0 <= {staged_len[10:8], rx_byte};
                2'd1: bank_len_1 <= {staged_len[10:8], rx_byte};
                2'd2: bank_len_2 <= {staged_len[10:8], rx_byte};
                default: bank_len_3 <= {staged_len[10:8], rx_byte};
              endcase
              if ({staged_len[10:8], rx_byte} == 11'd0) begin
                if (stage_is_bank_cmd) begin
                  rsp_buf[0] <= SYNC_RSP;
                  rsp_buf[1] <= 8'h91;
                  rsp_buf[2] <= {6'd0, stage_bank_sel};
                  rsp_buf[3] <= 8'h00;
                  rsp_buf[4] <= 8'h00;
                  rsp_buf[5] <= 8'h00;
                  rsp_buf[6] <= 8'h00;
                  rsp_len    <= 4'd7;
                end else begin
                  rsp_buf[0] <= SYNC_RSP;
                  rsp_buf[1] <= 8'h90;
                  rsp_buf[2] <= 8'h00;
                  rsp_buf[3] <= 8'h00;
                  rsp_buf[4] <= 8'h00;
                  rsp_buf[5] <= 8'h00;
                  rsp_len    <= 4'd6;
                end
                rsp_idx <= 4'd0;
                state   <= ST_TX_BUF;
              end else begin
                state <= ST_STAGE_WORDS;
              end
            end
          end
        end

        ST_STAGE_WORDS: begin
          if (rx_valid) begin
            staged_crc <= next_staged_crc;
            if (!stage_half) begin
              stage_hi_byte <= rx_byte;
              stage_half    <= 1'b1;
            end else begin
              stage_half <= 1'b0;
              if (stage_idx < (11'd1 << BANK_AW)) begin
                prog_we      <= 1'b1;
                prog_wr_addr <= {stage_bank_sel, stage_idx[BANK_AW-1:0]};
                prog_wr_data <= {stage_hi_byte, rx_byte};
              end
              if (stage_idx + 11'd1 >= staged_len) begin
                if (stage_is_bank_cmd) begin
                  rsp_buf[0] <= SYNC_RSP;
                  rsp_buf[1] <= 8'h91;
                  rsp_buf[2] <= {6'd0, stage_bank_sel};
                  rsp_buf[3] <= {5'd0, staged_len[10:8]};
                  rsp_buf[4] <= staged_len[7:0];
                  rsp_buf[5] <= next_staged_crc[15:8];
                  rsp_buf[6] <= next_staged_crc[7:0];
                  rsp_len    <= 4'd7;
                end else begin
                  rsp_buf[0] <= SYNC_RSP;
                  rsp_buf[1] <= 8'h90;
                  rsp_buf[2] <= {5'd0, staged_len[10:8]};
                  rsp_buf[3] <= staged_len[7:0];
                  rsp_buf[4] <= next_staged_crc[15:8];
                  rsp_buf[5] <= next_staged_crc[7:0];
                  rsp_len    <= 4'd6;
                end
                rsp_idx <= 4'd0;
                state   <= ST_TX_BUF;
              end else begin
                stage_idx <= stage_idx + 11'd1;
              end
            end
          end
        end

        // -------------------------------------------------------------------
        // CMD_EXEC: [flags, exp_crc_hi, exp_crc_lo, cap3, cap2, cap1, cap0]
        // -------------------------------------------------------------------
        ST_EXEC_HDR: begin
          if (rx_valid) begin
            case (hdr_idx)
              3'd0: begin exec_flags              <= rx_byte; hdr_idx <= 3'd1; end
              3'd1: begin exec_exp_crc[15:8]      <= rx_byte; hdr_idx <= 3'd2; end
              3'd2: begin exec_exp_crc[7:0]       <= rx_byte; hdr_idx <= 3'd3; end
              3'd3: begin exec_cap_cycles[31:24]  <= rx_byte; hdr_idx <= 3'd4; end
              3'd4: begin exec_cap_cycles[23:16]  <= rx_byte; hdr_idx <= 3'd5; end
              3'd5: begin exec_cap_cycles[15:8]   <= rx_byte; hdr_idx <= 3'd6; end
              default: begin
                exec_cap_cycles[7:0] <= rx_byte;
                capture_done         <= 1'b0;
                load_drop_cycle      <= 1'b0;
                load_bank            <= first_nonempty_bank;
                first_bank_crc       <= 1'b1;
                dut_serial_bit       <= 1'b0;
                dut_crc_hi_sel       <= 1'b0;
                prog_rd_addr         <= {first_nonempty_bank, BANK_ADDR_0};
                rst_cnt              <= 4'd0;
                cur_crc_lo           <= 8'h00;
                hw_crc               <= 16'h0000;
                crc_match_flag       <= 1'b0;
                crc_abort_flag       <= 1'b0;
                if (!log_en) trace_count <= 12'd0;
                trace_overflow       <= 1'b0;
                if (exec_flags[4] && !exec_flags[0]) begin
                  // Non-resetting live capture on an already-running DUT (#887)
                  load_mode_active <= 1'b0;
                  ran_flag         <= dut_in_run;
                  if (exec_flags[2] && dut_in_run) begin
                    cap_first <= 1'b1;
                    cap_idx   <= 32'd0;
                    state     <= ST_EXEC_CAPTURE;
                  end else begin
                    state <= ST_EXEC_FLUSH;
                  end
                end else begin
                  dut_rst_n        <= 1'b0;
                  dut_in_run       <= 1'b0;
                  load_mode_active <= exec_flags[0];
                  ran_flag         <= 1'b0;
                  state            <= ST_EXEC_RST;
                end
              end
            endcase
          end
        end

        ST_EXEC_RST: begin
          // Hold dut_rst_n low for 8 clocks while prog_rd_data settles on first_nonempty_bank[0]
          if (rst_cnt < 4'd7) begin
            rst_cnt <= rst_cnt + 4'd1;
          end else begin
            dut_rst_n <= 1'b1;
            if (!exec_serial_load) begin
              load_mode_active <= 1'b0;
              state            <= ST_EXEC_BOOT_SMP;
            end else begin
              load_mode_active <= 1'b1;
              load_shift_word  <= prog_rd_data;
              prog_rd_addr     <= {load_bank, BANK_ADDR_1};
              load_word_idx    <= 11'd0;
              load_bit_idx     <= 4'd0;
              state            <= ST_EXEC_MODE_SMP;
            end
          end
        end

        // Boot-ROM path: on this rising edge DUT latches MODE==0 and sets run_phase_r<=1
        ST_EXEC_BOOT_SMP: begin
          if (exec_run_cap) begin
            dut_in_run     <= 1'b1;
            ran_flag       <= 1'b1;
            cap_first      <= 1'b1;
            cap_idx        <= 32'd0;
            if (!log_en) trace_count <= 12'd0;
            trace_overflow <= 1'b0;
            state          <= ST_EXEC_CAPTURE;
          end else begin
            dut_in_run <= 1'b1;
            ran_flag   <= 1'b1;
            state      <= ST_EXEC_FLUSH;
          end
        end

        // Serial-load path: on this rising edge all 4 PMs latch MODE==1 (no bit shifted yet)
        ST_EXEC_MODE_SMP: begin
          if (!any_bank_staged) begin
            dut_crc_hi_sel <= 1'b0;
            state          <= ST_EXEC_CRC_LO;
          end else begin
            dut_serial_bit <= load_shift_word[15];
            load_bit_idx   <= 4'd0;
            state          <= ST_EXEC_SHIFT;
          end
        end

        // Shift 1 bit per 50 MHz clock MSB-first into `load_bank`; commit on bit_idx == 15
        ST_EXEC_SHIFT: begin
          if (load_bit_idx < 4'd15) begin
            dut_serial_bit <= load_shift_word[4'd14 - load_bit_idx];
            load_bit_idx   <= load_bit_idx + 4'd1;
          end else begin
            // Word `load_word_idx` commits to `load_bank` SRAM + PM_CRC on THIS rising edge
            if (load_word_idx + 11'd1 < cur_bank_len) begin
              dut_serial_bit  <= prog_rd_data[15];
              load_shift_word <= prog_rd_data;
              load_word_idx   <= load_word_idx + 11'd1;
              prog_rd_addr    <= {load_bank, load_word_idx[BANK_AW-1:0] + BANK_ADDR_2};
              load_bit_idx    <= 4'd0;
            end else begin
              // Bank `load_bank` complete: pre-fetch next_bank[0] while reading PM_CRC lo/hi!
              dut_serial_bit <= 1'b0;
              dut_crc_hi_sel <= 1'b0;
              prog_rd_addr   <= {next_bank, BANK_ADDR_0};
              state          <= ST_EXEC_CRC_LO;
            end
          end
        end

        ST_EXEC_CRC_LO: begin
          cur_crc_lo     <= dut_uo_out;
          dut_crc_hi_sel <= 1'b1;
          state          <= ST_EXEC_CRC_HI;
        end

        ST_EXEC_CRC_HI: begin
          hw_crc         <= folded_hw_crc;
          first_bank_crc <= 1'b0;
          dut_crc_hi_sel <= 1'b0;

          if (has_next_bank) begin
            // Atomically switch ui_in[3:2] to `next_bank` with its Word 0 MSB already on ui_in[0]!
            load_bank       <= next_bank;
            dut_serial_bit  <= prog_rd_data[15];
            load_shift_word <= prog_rd_data;
            prog_rd_addr    <= {next_bank, BANK_ADDR_1};
            load_word_idx   <= 11'd0;
            load_bit_idx    <= 4'd0;
            state           <= ST_EXEC_SHIFT;
          end else begin
            crc_match_flag <= final_crc_ok;
            if (exec_check_crc && !final_crc_ok) begin
              // Abort before run_phase per DR 0013
              dut_rst_n        <= 1'b0;
              load_mode_active <= 1'b0;
              crc_abort_flag   <= 1'b1;
              ran_flag         <= 1'b0;
              state            <= ST_EXEC_FLUSH;
            end else if (!exec_run_cap) begin
              // Load-and-verify only: hold reset so SRAM stays intact
              dut_rst_n        <= 1'b0;
              load_mode_active <= 1'b0;
              ran_flag         <= 1'b0;
              state            <= ST_EXEC_FLUSH;
            end else begin
              // Drop MODE to transition all loaded engines into run_phase on next edge
              load_mode_active <= 1'b0;
              load_drop_cycle  <= 1'b1;
              state            <= ST_EXEC_DROP_MD;
            end
          end
        end

        // On this rising edge DUT sees !mode_pin -> run_phase_r <= 1'b1 (Cycle 0 begins!)
        ST_EXEC_DROP_MD: begin
          load_drop_cycle <= 1'b0;
          dut_in_run      <= 1'b1;
          ran_flag        <= 1'b1;
          cap_first       <= 1'b1;
          cap_idx         <= 32'd0;
          if (!log_en) trace_count <= 12'd0;
          trace_overflow  <= 1'b0;
          state           <= ST_EXEC_CAPTURE;
        end

        // Cycle-exact 24-bit RLE capture at full 50 MHz clock rate
        ST_EXEC_CAPTURE: begin
          if (cap_first) begin
            rle_val   <= dut_pins;
            rle_run   <= 16'd1;
            cap_first <= 1'b0;
            if (exec_cap_cycles == 32'd0) begin
              state <= ST_EXEC_FLUSH;
            end else begin
              cap_idx <= 32'd1;
            end
          end else begin
            if ((dut_pins == rle_val) && (rle_run != 16'hFFFF)) begin
              rle_run <= rle_run + 16'd1;
            end else begin
              if (log_en) begin
                // the event log owns the trace memory
              end else if (trace_count < TRACE_DEPTH[11:0]) begin
                trace_we      <= 1'b1;
                trace_wr_addr <= trace_count[10:0];
                trace_wr_data <= {rle_run, rle_val};
                trace_count   <= trace_count + 12'd1;
              end else begin
                trace_overflow <= 1'b1;
              end
              rle_val <= dut_pins;
              rle_run <= 16'd1;
            end

            if (cap_idx >= exec_cap_cycles) begin
              state <= ST_EXEC_FLUSH;
            end else begin
              cap_idx <= cap_idx + 32'd1;
            end
          end
        end

        ST_EXEC_FLUSH: begin
          if (ran_flag && exec_run_cap && !log_en) begin
            if (trace_count < TRACE_DEPTH[11:0]) begin
              trace_we      <= 1'b1;
              trace_wr_addr <= trace_count[10:0];
              trace_wr_data <= {rle_run, rle_val};
              trace_count   <= trace_count + 12'd1;
            end else begin
              trace_overflow <= 1'b1;
            end
            capture_done <= 1'b1;
          end

          if (exec_hold_rst && ran_flag) begin
            dut_rst_n  <= 1'b0;
            dut_in_run <= 1'b0;
          end

          rsp_buf[0] <= SYNC_RSP;
          rsp_buf[1] <= 8'hA0;
          rsp_buf[2] <= {
              3'b000,
              (ran_flag && exec_run_cap),
              crc_abort_flag,
              (trace_overflow || (ran_flag && exec_run_cap && (trace_count >= TRACE_DEPTH[11:0]))),
              ran_flag,
              crc_match_flag
          };
          rsp_buf[3] <= hw_crc[15:8];
          rsp_buf[4] <= hw_crc[7:0];
          if (ran_flag && exec_run_cap && (trace_count < TRACE_DEPTH[11:0])) begin
            rsp_buf[5] <= {4'b0000, trace_count_inc[11:8]};
            rsp_buf[6] <= trace_count_inc[7:0];
          end else begin
            rsp_buf[5] <= {4'b0000, trace_count[11:8]};
            rsp_buf[6] <= trace_count[7:0];
          end
          rsp_len <= 4'd7;
          rsp_idx <= 4'd0;
          state   <= ST_TX_BUF;
        end

        // -------------------------------------------------------------------
        // CMD_READ_TRACE: [start_hi, start_lo, cnt_hi, cnt_lo]
        // -------------------------------------------------------------------
        ST_TRACE_HDR: begin
          if (rx_valid) begin
            case (hdr_idx)
              3'd0: begin tr_start[11:8]   <= rx_byte[3:0]; hdr_idx <= 3'd1; end
              3'd1: begin tr_start[7:0]    <= rx_byte;      hdr_idx <= 3'd2; end
              3'd2: begin tr_req_cnt[11:8] <= rx_byte[3:0]; hdr_idx <= 3'd3; end
              default: begin
                tr_req_cnt    <= tr_eff_cnt;
                tr_rem        <= tr_eff_cnt;
                trace_rd_addr <= tr_start[10:0];
                tr_cksum      <= {4'b0000, tr_eff_cnt[11:8]} ^ tr_eff_cnt[7:0];
                hdr_idx       <= 3'd0;
                state         <= ST_TRACE_TX_HDR;
              end
            endcase
          end
        end

        ST_TRACE_TX_HDR: begin
          if (tx_ready) begin
            tx_req <= 1'b1;
            case (hdr_idx)
              3'd0: begin tx_req_byte <= SYNC_RSP;                    hdr_idx <= 3'd1; end
              3'd1: begin tx_req_byte <= 8'hB0;                       hdr_idx <= 3'd2; end
              3'd2: begin tx_req_byte <= {4'b0000, tr_req_cnt[11:8]}; hdr_idx <= 3'd3; end
              default: begin
                tx_req_byte <= tr_req_cnt[7:0];
                if (tr_rem == 12'd0) begin
                  state <= ST_TRACE_TX_CKS;
                end else begin
                  state <= ST_TRACE_RD_WAIT;
                end
              end
            endcase
          end
        end

        ST_TRACE_RD_WAIT: begin
          state <= ST_TRACE_RD_LAT;
        end

        ST_TRACE_RD_LAT: begin
          tr_entry_buf  <= trace_rd_data;
          trace_rd_addr <= trace_rd_addr + 11'd1;
          tr_byte_idx   <= 3'd0;
          state         <= ST_TRACE_TX_REC;
        end

        ST_TRACE_TX_REC: begin
          if (tx_ready) begin
            tx_req      <= 1'b1;
            tx_req_byte <= tr_cur_byte;
            tr_cksum    <= tr_cksum ^ tr_cur_byte;
            if (tr_byte_idx < 3'd4) begin
              tr_byte_idx <= tr_byte_idx + 3'd1;
            end else begin
              if (tr_rem <= 12'd1) begin
                state <= ST_TRACE_TX_CKS;
              end else begin
                tr_rem <= tr_rem - 12'd1;
                state  <= ST_TRACE_RD_WAIT;
              end
            end
          end
        end

        ST_TRACE_TX_CKS: begin
          if (tx_ready) begin
            tx_req      <= 1'b1;
            tx_req_byte <= tr_cksum;
            state       <= ST_WAIT_SYNC;
          end
        end

        // -------------------------------------------------------------------
        // CMD_SOFT_RESET: [hold_rst]
        // -------------------------------------------------------------------
        ST_SRST_RX: begin
          if (rx_valid) begin
            load_mode_active <= 1'b0;
            load_drop_cycle  <= 1'b0;
            dut_rst_n        <= (rx_byte == 8'h00);
            dut_in_run       <= (rx_byte == 8'h00);
            rsp_buf[0]       <= SYNC_RSP;
            rsp_buf[1]       <= 8'hC0;
            rsp_buf[2]       <= rx_byte;
            rsp_len          <= 4'd3;
            rsp_idx          <= 4'd0;
            state            <= ST_TX_BUF;
          end
        end

        // -------------------------------------------------------------------
        // Generic Response Packet Streamer
        // -------------------------------------------------------------------
        ST_TX_BUF: begin
          if (tx_ready) begin
            tx_req      <= 1'b1;
            tx_req_byte <= rsp_buf[rsp_idx[2:0]];
            if (rsp_idx + 4'd1 >= rsp_len) begin
              state <= ST_WAIT_SYNC;
            end else begin
              rsp_idx <= rsp_idx + 4'd1;
            end
          end
        end

        default: begin
          state <= ST_WAIT_SYNC;
        end
      endcase
    end
  end

endmodule

`default_nettype wire
