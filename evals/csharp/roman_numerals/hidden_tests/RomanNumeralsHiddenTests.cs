using Kata;
using Xunit;

namespace Hidden.Tests;

public class RomanTests
{
    [Theory]
    [InlineData(1, "I")]
    [InlineData(4, "IV")]
    [InlineData(1994, "MCMXCIV")]
    [InlineData(3999, "MMMCMXCIX")]
    public void Converts(int value, string roman)
    {
        Assert.Equal(roman, RomanNumerals.ToRoman(value));
        Assert.Equal(value, RomanNumerals.FromRoman(roman));
    }

    [Fact]
    public void RoundTripsAll()
    {
        for (var n = 1; n <= 3999; n++)
        {
            Assert.Equal(n, RomanNumerals.FromRoman(RomanNumerals.ToRoman(n)));
        }
    }

    [Fact]
    public void RejectsInvalid()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => RomanNumerals.ToRoman(0));
        Assert.Throws<ArgumentOutOfRangeException>(() => RomanNumerals.ToRoman(4000));
        Assert.Throws<FormatException>(() => RomanNumerals.FromRoman("IIII"));
        Assert.Throws<FormatException>(() => RomanNumerals.FromRoman(""));
        Assert.Throws<ArgumentNullException>(() => RomanNumerals.FromRoman(null!));
    }
}
