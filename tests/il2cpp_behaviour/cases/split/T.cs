// Two protected calls with the same handler, separated by a call whose exception must escape.
using System;
using System.Runtime.CompilerServices;

public static class T
{
    public static string log;

    [MethodImpl(MethodImplOptions.NoInlining)]
    static void Step(int k, int n)
    {
        log += n.ToString();
        if (k == n) throw new ArgumentException("step " + n);
        if (k == n + 4) throw new InvalidOperationException();
    }

    public static void M0000(int k)
    {
        log = "";
        for (int i = 0; i < 2; i++)
        {
            try { Step(k, i * 2 + 1); }
            catch (ArgumentException e) { log += e.Message; break; }
            if (i == 0) Step(k, 2);
        }
        log += "!";
    }
}
