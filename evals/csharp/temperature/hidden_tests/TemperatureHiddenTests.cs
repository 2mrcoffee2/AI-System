using Kata;
using Xunit;

namespace Hidden.Tests;

public class TemperatureTests
{
    [Theory]
    [InlineData(0, 32)]
    [InlineData(100, 212)]
    [InlineData(-40, -40)]
    public void Converts(double celsius, double fahrenheit)
    {
        Assert.Equal(fahrenheit, Temperature.CelsiusToFahrenheit(celsius), 6);
        Assert.Equal(celsius, Temperature.FahrenheitToCelsius(fahrenheit), 6);
    }

    [Fact]
    public void RejectsBelowAbsoluteZero()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => Temperature.CelsiusToFahrenheit(-300));
        Assert.Throws<ArgumentOutOfRangeException>(() => Temperature.FahrenheitToCelsius(-500));
        Assert.Throws<ArgumentOutOfRangeException>(() => Temperature.CelsiusToFahrenheit(double.NaN));
        Assert.Equal(-459.67, Temperature.CelsiusToFahrenheit(-273.15), 6);
    }
}
