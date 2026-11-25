namespace Standard
{
    /// <summary>Проверка профиля netstandard2.1 без новых возможностей языка.</summary>
    public static class Clamp
    {
        public static float Value(float value, float min, float max)
        {
            return value < min ? min : value > max ? max : value;
        }
    }
}
