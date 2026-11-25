namespace Kata;

/// <summary>Частоты слов.</summary>
public static class WordCounter
{
    /// <summary>Слово → число вхождений, без учёта регистра.</summary>
    public static IReadOnlyDictionary<string, int> Count(string text)
    {
        ArgumentNullException.ThrowIfNull(text);
        var result = new Dictionary<string, int>(StringComparer.Ordinal);
        var start = -1;
        for (var index = 0; index <= text.Length; index++)
        {
            var inWord = index < text.Length && char.IsLetterOrDigit(text[index]);
            if (inWord && start < 0)
            {
                start = index;
            }
            else if (!inWord && start >= 0)
            {
                var word = text[start..index].ToLowerInvariant();
                result[word] = result.GetValueOrDefault(word) + 1;
                start = -1;
            }
        }

        return result;
    }
}
