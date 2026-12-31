// SPDX-License-Identifier: Apache-2.0
// Test fixture for the existing ASIC top. No GPIO header outputs are enabled.
// The bridge's volatile SPI image RAM write port loads input changes instead.
// This fixture never receives expected outputs. The host reads the three
// registered chip output ports back through the normal bridge trace BRAM.
module replay_top (
    input wire clk_50mhz,
    input wire usb_rx,
    output wire usb_tx
);
  reg [5:0] por = 0;
  always @(posedge clk_50mhz)
    if (!por[5]) por <= por + 1'b1;

  wire rst_n, running;
  wire [7:0] bridge_ui, uo, uio, oe;
  wire wr;
  wire [13:0] addr;
  wire [7:0] data;
  wire [15:0] stimulus;
  wire visible;

  replay_inputs u_replay (
    .clk(clk_50mhz), .running(running), .wr(wr), .addr(addr), .data(data),
    .stimulus(stimulus), .visible(visible)
  );

  host_bridge u_host_bridge (
    .clk(clk_50mhz), .sys_rst_n(por[5]), .uart_rx(usb_rx), .uart_tx(usb_tx),
    .ui_ext_in(8'b0), .dut_rst_n(rst_n), .dut_ui_in(bridge_ui),
    .dut_in_run(running), .dut_uo_out(visible ? uo : 8'b0),
    .dut_uio_out(visible ? uio : 8'b0), .dut_uio_oe(visible ? oe : 8'b0),
    .lane_a2b_mon(4'b0), .lane_b2a_mon(4'b0), .peer_status(4'b0), .link_error(1'b0),
    .flash_wr_en(wr), .flash_wr_addr(addr), .flash_wr_data(data)
  );

  tt_um_2amlogic_protocol_emulator u_dut (
    .ui_in(running ? stimulus[15:8] : bridge_ui), .uo_out(uo),
    .uio_in(running ? stimulus[7:0] : 8'b0), .uio_out(uio), .uio_oe(oe),
    .ena(1'b1), .clk(clk_50mhz), .rst_n(rst_n)
  );
endmodule

module replay_inputs (
    input wire clk, running, wr,
    input wire [13:0] addr,
    input wire [7:0] data,
    output wire [15:0] stimulus,
    output wire visible
);
  // Word 0 is the RLE window start. Other words are {duration-1, UI, UIO},
  // transmitted least significant byte first. Duration ffff holds to the end.
  reg [23:0] partial;
  // Register the first input during staging. Prefetch the following word
  // so even adjacent edges stay one cycle apart without a BRAM -> DUT path.
  reg [31:0] first, current;
  reg [11:0] next_index;
  wire advance;
  // During staging the bridge holds the DUT in reset. No test can
  // consume a word while the host writes it. The four 1K banks each
  // use a pair of the same 18-kbit blocks as the program memory.
  wire [31:0] word = {data, partial};
  wire [11:0] rd_addr = running ? next_index : 12'd2;
  wire rd = !running || advance;
  reg [1:0] bank;
  wire [31:0] stage [0:3];
  genvar i;
  generate for (i = 0; i < 4; i = i + 1) begin : inputs
    (* no_rw_check *) reg [31:0] storage [0:1023];
    reg [31:0] q;
    always @(posedge clk) begin
      if (wr && addr[1:0] == 3 && addr[13:12] == i)
        storage[addr[11:2]] <= word;
      if (rd) q <= storage[rd_addr[9:0]];
    end
    assign stage[i] = q;
  end endgenerate
  reg [15:0] offset = 0;
  always @(posedge clk)
    if (wr) begin
      case (addr[1:0])
        0: partial[7:0] <= data;
        1: partial[15:8] <= data;
        2: partial[23:16] <= data;
        3: begin
          if (addr[13:2] == 0) offset <= partial[15:0];
          if (addr[13:2] == 1) first <= word;
        end
      endcase
    end

  reg [15:0] age;
  assign advance = age == current[31:16] && age != 16'hffff;
  always @(posedge clk) begin
    if (rd) bank <= rd_addr[11:10];
    if (!running) current <= first;
    else if (advance) current <= stage[bank];
    if (!running) next_index <= 3;
    else if (advance) next_index <= next_index + 1'b1;
    if (!running || advance) age <= 0;
    else if (age != 16'hffff) age <= age + 1'b1;
  end
  assign stimulus = current[15:0];

  // Long SD traces use overlapping executions. Mask only the bridge's
  // observation path before the requested window. CRC readout during serial
  // loading and the chip's actual inputs and outputs are never delayed.
  reg [15:0] skip;
  always @(posedge clk)
    if (!running) skip <= offset;
    else if (skip != 0) skip <= skip - 1'b1;
  assign visible = !running || skip == 0;
endmodule
