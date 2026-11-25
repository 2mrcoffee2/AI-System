using Calc;
using Xunit;

namespace Calc.Tests;

public class CalculatorTests
{
    [Fact]
    public void AddSumsNumbers()
    {
        Assert.Equal(5, Calculator.Add(2, 3));
    }

    [Theory]
    [InlineData(12, 18, 6)]
    [InlineData(-4, 6, 2)]
    [InlineData(7, 0, 7)]
    public void GcdHandlesSigns(int left, int right, int expected)
    {
        Assert.Equal(expected, Calculator.Gcd(left, right));
    }
}
