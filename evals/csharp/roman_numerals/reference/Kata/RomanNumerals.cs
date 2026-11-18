using System.Text;

namespace Kata;

/// <summary>Римские числа.</summary>
public static class RomanNumerals
{
    private static readonly (int Value, string Symbol)[] Table =
    [
        (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
        (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
    ];

    /// <summary>Число в римскую запись.</summary>
    public static string ToRoman(int value)
    {
        ArgumentOutOfRangeException.ThrowIfLessThan(value, 1);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(value, 3999);
        var builder = new StringBuilder();
        foreach (var (number, symbol) in Table)
        {
            while (value >= number)
            {
                builder.Append(symbol);
                value -= number;
            }
        }

        return builder.ToString();
    }

    /// <summary>Римская запись в число.</summary>
    public static int FromRoman(string text)
    {
        ArgumentNullException.ThrowIfNull(text);
        var total = 0;
        var index = 0;
        foreach (var (number, symbol) in Table)
        {
            while (string.CompareOrdinal(text, index, symbol, 0, symbol.Length) == 0 && index < text.Length)
            {
                total += number;
                index += symbol.Length;
            }
        }

        if (index != text.Length || total == 0 || total > 3999 || ToRoman(total) != text)
        {
            throw new FormatException("Некорректная римская запись");
        }

        return total;
    }
}
