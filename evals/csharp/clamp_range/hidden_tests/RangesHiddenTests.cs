using Kata;
using Xunit;

namespace Hidden.Tests;

public class RangesTests
{
    [Theory]
    [InlineData(5, 0, 10, 5)]
    [InlineData(-3, 0, 10, 0)]
    [InlineData(42, 0, 10, 10)]
    [InlineData(7, 7, 7, 7)]
    public void ClampsIntoRange(int value, int low, int high, int expected)
    {
        Assert.Equal(expected, Ranges.Clamp(value, low, high));
    }

    [Fact]
    public void RejectsInvertedRange()
    {
        Assert.Throws<ArgumentException>(() => Ranges.Clamp(1, 5, 2));
    }
}
