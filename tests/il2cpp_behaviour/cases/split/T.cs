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

    // A loop that the compiler unrolls: every round has its own copy of the finally block, and what comes after the loop
    // follows the last copy without a jump. It must not end up inside the last try block.
    [MethodImpl(MethodImplOptions.NoInlining)] static void Log(string s) { log += s + ";"; }
    static string tail = "t";

    static string Rounds(int k)
    {
        int left = k & 3, n = 1; double d = 1.25; string s = "s";
        Step(k, 1);
        for (int i = 0; i < 3; i++) { try { Step(k, 2); if (d < 12) continue; if ((k & 7) == 1) continue; s = s + left; } finally { Log("f"); } if ((n * 9) < 13) return s; Log("never" + i); }
        Log("end" + n);
        return tail + left;
    }

    public static void M0001(int k)
    {
        log = "";
        Log("v" + Rounds(k));
    }

    // The same without a loop: code right after the finally block that raises an error of its own.
    public static void M0002(int k)
    {
        log = "";
        try { Step(k, 1); } finally { log += "f"; }
        log += "a" + k;
        try { Step(k, 2); } finally { log += "g"; }
        Step(k, 3);
        log += "b" + k;
    }
}
