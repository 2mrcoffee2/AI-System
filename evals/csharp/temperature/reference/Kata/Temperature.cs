namespace Kata;

/// <summary>Перевод температур.</summary>
public static class Temperature
{
    private const double AbsoluteZeroCelsius = -273.15;
    private const double AbsoluteZeroFahrenheit = -459.67;

    /// <summary>Цельсий в Фаренгейт.</summary>
    public static double CelsiusToFahrenheit(double celsius)
    {
        if (double.IsNaN(celsius) || celsius < AbsoluteZeroCelsius)
        {
            throw new ArgumentOutOfRangeException(nameof(celsius));
        }

        return (celsius * 9 / 5) + 32;
    }

    /// <summary>Фаренгейт в Цельсий.</summary>
    public static double FahrenheitToCelsius(double fahrenheit)
    {
        if (double.IsNaN(fahrenheit) || fahrenheit < AbsoluteZeroFahrenheit)
        {
            throw new ArgumentOutOfRangeException(nameof(fahrenheit));
        }

        return (fahrenheit - 32) * 5 / 9;
    }
}
