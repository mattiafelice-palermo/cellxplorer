# 117. Time/Capacity series Shades

In **Plot style → Lines → Series appearance**, select a series and enable **Shades** beside its
colour and opacity. Voltage, current, inventory and derivative lines can use different drivers.
Selecting multiple series applies a choice to those series together.

## Quantities and scale

Choose a numeric quantity recorded or derived at the same acquisition row. Options include
test time, counted and local cycles, electrode potentials, current and its normalizations,
capacity, charge balance, estimated SOC, derivative quantities and additional numeric source
columns. An overlap or consecutive capacity coordinate can also drive a ramp. Each coordinate
retains its units and reference when the visible window changes.

Half-cycle capacity adds verified measured transfer from the start of the active polarity.
A rest has no half-cycle value. Resuming the same direction continues the half. A polarity
reversal starts the next half at its first measured increment. Total throughput adds verified
absolute transfer over the ordered Cell. Estimated SOC uses the starting SOC and measured
or mass-based capacity reference from [Spec 116](116-time-capacity-charge-balance.md).
An unknown transfer makes the subsequent absolute inventory unknown.

The two endpoints each have a colour and opacity. Continuous mode interpolates between them.
Fixed intervals start at the low bound, in the selected quantity’s units. Cycle number defaults
to intervals one cycle wide. The automatic range spans the complete selected Cell histories.
Users can set numerical bounds and clamp the colours at either end. Series sharing a quantity
share its scale. A series override can change the endpoints, progression or bounds independently.
Missing driver values use the stored base appearance. Enabling Shades disables base colour
and opacity editing for the selection. Turning it off restores those controls and their values.
Cycle number uses the counted Cell cycles, including measured pairs for a continued BioLogic Cell.

## Rendering and persistence

Project and align drivers before windowing and display sampling. Only enabled drivers enter
the scientific request identity. Colours, opacity, bounds and interval widths belong to the plot
presentation. Colour strokes share a bounded set of Plotly traces, and the figure identifies each
scale above the axes. Hover and scientific exports use the original readings. Saved views,
figure exports and portable reports use the same renderer. Existing plots start with Shades off.
