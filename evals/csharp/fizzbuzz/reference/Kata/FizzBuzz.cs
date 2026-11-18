using System.Globalization;

namespace Kata;

/// <summary>Игра FizzBuzz.</summary>
public static class FizzBuzz
{
    /// <summary>Ответ для одного числа.</summary>
    public static string Say(int n)
    {
        ArgumentOutOfRangeException.ThrowIfLessThan(n, 1);
        if (n % 15 == 0)
        {
            return "FizzBuzz";
        }

        if (n % 3 == 0)
        {
            return "Fizz";
        }

        return n % 5 == 0 ? "Buzz" : n.ToString(CultureInfo.InvariantCulture);
    }

    /// <summary>Ответы для чисел от 1 до count.</summary>
    public static IReadOnlyList<string> Sequence(int count)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(count);
        return Enumerable.Range(1, count).Select(Say).ToList();
    }
}
