using System.Globalization;
using System.Text;

namespace Kata;

/// <summary>Кодирование длин серий.</summary>
public static class RunLength
{
    /// <summary>Сжать строку.</summary>
    public static string Encode(string text)
    {
        ArgumentNullException.ThrowIfNull(text);
        var builder = new StringBuilder();
        for (var index = 0; index < text.Length;)
        {
            var end = index;
            while (end < text.Length && text[end] == text[index])
            {
                end++;
            }

            builder.Append((end - index).ToString(CultureInfo.InvariantCulture)).Append(text[index]);
            index = end;
        }

        return builder.ToString();
    }

    /// <summary>Распаковать строку.</summary>
    public static string Decode(string encoded)
    {
        ArgumentNullException.ThrowIfNull(encoded);
        var builder = new StringBuilder();
        var index = 0;
        while (index < encoded.Length)
        {
            var start = index;
            while (index < encoded.Length && char.IsAsciiDigit(encoded[index]))
            {
                index++;
            }

            if (start == index || index == encoded.Length)
            {
                throw new FormatException("Ожидалось число и символ");
            }

            var count = int.Parse(encoded.AsSpan(start, index - start), CultureInfo.InvariantCulture);
            builder.Append(encoded[index], count);
            index++;
        }

        return builder.ToString();
    }
}
