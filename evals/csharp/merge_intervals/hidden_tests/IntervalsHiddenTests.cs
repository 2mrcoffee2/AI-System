using Kata;
using Xunit;

namespace Hidden.Tests;

public class IntervalsTests
{
    [Fact]
    public void MergesOverlappingAndTouching()
    {
        var merged = Intervals.Merge(new[] { (8, 10), (1, 3), (2, 6), (6, 7), (15, 18) });
        Assert.Equal(new[] { (1, 7), (8, 10), (15, 18) }, merged);
    }

    [Fact]
    public void HandlesEdgeCases()
    {
        Assert.Empty(Intervals.Merge(Array.Empty<(int, int)>()));
        Assert.Equal(new[] { (1, 5) }, Intervals.Merge(new[] { (1, 5), (2, 3) }));
        Assert.Throws<ArgumentException>(() => Intervals.Merge(new[] { (5, 1) }));
        Assert.Throws<ArgumentNullException>(() => Intervals.Merge(null!));
    }
}
