using System.Runtime.CompilerServices;

public static class Gauge
{
    public static int Level { get; private set; }
    public static bool Active { get; set; }
    public static void Raise(int by) { Level += by; if (Level > 40) { Active = true; Level = 40; } }
}
