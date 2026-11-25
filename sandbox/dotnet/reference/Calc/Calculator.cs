namespace Calc;

/// <summary>Эталонная библиотека для проверки образа без сети.</summary>
public static class Calculator
{
    /// <summary>Сумма двух чисел.</summary>
    public static int Add(int left, int right) => left + right;

    /// <summary>Наибольший общий делитель.</summary>
    public static int Gcd(int left, int right)
    {
        left = Math.Abs(left);
        right = Math.Abs(right);
        while (right != 0)
        {
            (left, right) = (right, left % right);
        }

        return left;
    }
}
