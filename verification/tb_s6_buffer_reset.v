// SPDX-License-Identifier: Apache-2.0
// Buffer 2 must not expose an SRAM word before its first store after reset.
// From the repository root, run
//   scratch=$(mktemp -d)
//   iverilog -g2012 -DFUNCTIONAL -s tb_s6_buffer_reset -o "$scratch/buf2.vvp" \
//     verification/tb_s6_buffer_reset.v rtl/protocol_extension.v rtl/vendor/RM_IHPSG13_1P*.v
//   vvp "$scratch/buf2.vvp"
`timescale 1ns/1ps

module tb_s6_buffer_reset;
  localparam [7:0] BUF2_RLO = 8'h34, BUF2_RHI = 8'h35,
                   BUF2_HI = 8'h36, BUF2_LO = 8'h37;
  reg clk = 0, rst_n = 0, before_store = 1;
  reg [3:0] wctl = 0, rctl = 0;
  reg [31:0] addr = 0, wdata = 0;
  wire [31:0] rdata;
  integer i;

  always #10 clk = ~clk;
  protocol_extension dut (
      .clk(clk), .rst_n(rst_n), .eng_rst_n({4{rst_n}}), .run_strobe(4'b0),
      .wctl(wctl), .rctl(rctl), .addr(addr), .wdata(wdata),
      .pin_ui_in(8'b0), .pin_uio_in(8'b0), .pin_uio_out(8'b0),
      .pin_uio_oe(8'b0), .pin_uio_od(8'b0), .rdata(rdata),
      .fetch_page(), .data_page()
  );

  // Use the physical read-enable port, independently of the RTL validity flag.
  always @(posedge clk)
    if (rst_n && before_store && dut.u_sram_b.A_REN !== 1'b0)
      $fatal(1, "Buffer 2 read enabled before first store");

  task write_control(input [7:0] port, input [7:0] data);
    begin
      @(negedge clk);
      addr = {24'b0, port};
      wdata = {24'b0, data};
      wctl = 1;
      @(negedge clk);
      wctl = 0;
    end
  endtask

  task check_byte(input [7:0] port, input [7:0] expected);
    begin
      @(negedge clk);
      addr = {24'b0, port};
      rctl = 1;
      #1;
      if (rdata[7:0] !== expected)
        $fatal(1, "port %h expected %h, read %h", port, expected, rdata[7:0]);
      @(negedge clk);
      rctl = 0;
    end
  endtask

  task reset_and_check;
    begin
      @(negedge clk);
      rst_n = 0;
      before_store = 1;
      repeat (3) @(negedge clk);
      rst_n = 1;
      // Sweep all addresses. Reading the low byte increments the pointer.
      for (i = 0; i < 1024; i = i + 1) begin
        repeat (4) @(negedge clk);
        if (dut.rptr2 !== i[9:0])
          $fatal(1, "expected read address %0d, got %h", i, dut.rptr2);
        check_byte(BUF2_HI, 0);
        check_byte(BUF2_LO, 0);
      end
    end
  endtask

  initial begin
    reset_and_check();
    write_control(BUF2_HI, 8'hc3);
    before_store = 0;
    write_control(BUF2_LO, 8'h5a);
    repeat (4) @(negedge clk);
    write_control(BUF2_RHI, 0);
    write_control(BUF2_RLO, 0);
    repeat (5) @(negedge clk);
    check_byte(BUF2_HI, 8'hc3);
    check_byte(BUF2_LO, 8'h5a);
    reset_and_check();
    $display("PASS Buffer 2, 1024 reads before store, C35A readback, 1024 reads after reset");
    $finish;
  end
endmodule
