`timescale 1ns/1ps
module lif (
    input wire [7:0] current,
    input wire clk,
    input wire rst_n,
    input wire adaptive_threshold,  // enable adaptive threshold  (enable when = 1, disable when = 0)
    input wire adaptive_beta,       // enable adaptive decay rate (enable when = 1, disable when = 0)
    output reg [7:0] state,
    output wire spike
);

//internal logic
endmodule