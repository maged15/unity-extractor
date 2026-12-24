// Small methods over private fields, forced inline: the machine code of the caller reads and writes the field itself.
using System.Runtime.CompilerServices;

public class Mask
{
    private int mask;
    public Mask(int mask) { this.mask = mask; }
    public byte Low { [MethodImpl(MethodImplOptions.AggressiveInlining)] get { return (byte)mask; } }
    public short Short { [MethodImpl(MethodImplOptions.AggressiveInlining)] get { return (short)mask; } }
    public uint Unsigned { [MethodImpl(MethodImplOptions.AggressiveInlining)] get { return (uint)mask; } }
    public long Wide { [MethodImpl(MethodImplOptions.AggressiveInlining)] get { return mask; } }
    public byte AsByte { [MethodImpl(MethodImplOptions.AggressiveInlining)] set { mask = value; } }
    public short AsShort { [MethodImpl(MethodImplOptions.AggressiveInlining)] set { mask = value; } }
    [MethodImpl(MethodImplOptions.AggressiveInlining)] public static explicit operator sbyte(Mask m) { return (sbyte)m.mask; }
    [MethodImpl(MethodImplOptions.AggressiveInlining)] public static explicit operator ushort(Mask m) { return (ushort)m.mask; }
    [MethodImpl(MethodImplOptions.NoInlining)] public int Raw() { return mask; }
}

public struct Cell
{
    private int value;
    public Cell(int value) { this.value = value; }
    public byte Low { [MethodImpl(MethodImplOptions.AggressiveInlining)] get { return (byte)value; } }
    public short Half { [MethodImpl(MethodImplOptions.AggressiveInlining)] get { return (short)value; } set { this.value = value; } }
}

public class Gauge
{
    private int level;
    public Gauge(int level) { this.level = level; }
    public virtual int Level { [MethodImpl(MethodImplOptions.AggressiveInlining)] get { return (short)level; } }
}

public class Fine : Gauge
{
    public Fine(int level) : base(level) { }
    public override int Level { get { return base.Level * 2 + 1; } }
}
