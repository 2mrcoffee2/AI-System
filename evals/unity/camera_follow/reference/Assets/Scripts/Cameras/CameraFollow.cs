using UnityEngine;

namespace Game
{
    /// <summary>Плавное следование камеры за целью.</summary>
    public sealed class CameraFollow : MonoBehaviour
    {
        [SerializeField] private Transform target;
        [SerializeField] private Vector3 offset = new Vector3(0f, 5f, -8f);
        [SerializeField, Min(0f)] private float smoothing = 5f;
        private Transform cachedTransform;

        public void SetTarget(Transform value)
        {
            target = value;
        }

        private void Awake()
        {
            cachedTransform = transform;
        }

        private void LateUpdate()
        {
            if (target == null) return;
            Vector3 desired = target.position + offset;
            cachedTransform.position = Vector3.Lerp(cachedTransform.position, desired, smoothing * Time.deltaTime);
            cachedTransform.LookAt(target);
        }
    }
}
