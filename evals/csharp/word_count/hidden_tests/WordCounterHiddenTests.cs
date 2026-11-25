using Kata;
using Xunit;

namespace Hidden.Tests;

public class WordCounterTests
{
    [Fact]
    public void CountsCaseInsensitive()
    {
        var counts = WordCounter.Count("Кот, кот и КОТ; dog-dog 42");
        Assert.Equal(3, counts["кот"]);
        Assert.Equal(1, counts["и"]);
        Assert.Equal(2, counts["dog"]);
        Assert.Equal(1, counts["42"]);
        Assert.Equal(4, counts.Count);
    }

    [Fact]
    public void HandlesEmptyAndNull()
    {
        Assert.Empty(WordCounter.Count("  ,.!  "));
        Assert.Throws<ArgumentNullException>(() => WordCounter.Count(null!));
    }
}
