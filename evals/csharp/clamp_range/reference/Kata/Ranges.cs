namespace Kata;

/// <summary>Ограничение чисел интервалом.</summary>
public static class Ranges
{
    /// <summary>Значение в пределах [low, high].</summary>
    public static int Clamp(int value, int low, int high)
    {
        if (low > high)
        {
            throw new ArgumentException("low больше high", nameof(low));
        }

        return Math.Min(Math.Max(value, low), high);
    }
}
