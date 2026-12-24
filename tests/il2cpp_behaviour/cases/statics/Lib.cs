// A colour as one private int under four public bytes, kept in static readonly fields.
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;

[StructLayout(LayoutKind.Explicit)]
public struct Tint
{
    [FieldOffset(0)] private int packed;
    [FieldOffset(0)] public byte r;
    [FieldOffset(1)] public byte g;
    [FieldOffset(2)] public byte b;
    [FieldOffset(3)] public byte a;
    public Tint(byte r, byte g, byte b, byte a) { packed = 0; this.r = r; this.g = g; this.b = b; this.a = a; }
    public Tint(int value) { r = g = b = a = 0; packed = value; }
    public int Packed { [MethodImpl(MethodImplOptions.AggressiveInlining)] get { return packed; } [MethodImpl(MethodImplOptions.AggressiveInlining)] set { packed = value; } }
    public static readonly Tint Red = new Tint(unchecked((int)0xFF0000FF));
    public static readonly Tint Mixed = new Tint(unchecked((int)0x80FF7F01));
}
