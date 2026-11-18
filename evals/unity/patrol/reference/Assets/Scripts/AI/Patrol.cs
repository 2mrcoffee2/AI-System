using UnityEngine;

namespace Game
{
    /// <summary>Патрулирование по точкам по кругу.</summary>
    public sealed class Patrol : MonoBehaviour
    {
        [SerializeField] private Transform[] waypoints = new Transform[0];
        [SerializeField, Min(0f)] private float speed = 2f;
        [SerializeField, Min(0.01f)] private float arriveDistance = 0.1f;
        private Transform cachedTransform;
        private int currentIndex;

        public int CurrentIndex => currentIndex;

        public void SetWaypoints(Transform[] points)
        {
            waypoints = points ?? new Transform[0];
            currentIndex = 0;
        }

        public Vector3 NextTarget()
        {
            Transform self = cachedTransform != null ? cachedTransform : transform;
            return waypoints.Length == 0 ? self.position : waypoints[currentIndex].position;
        }

        private void Awake()
        {
            cachedTransform = transform;
        }

        private void Update()
        {
            if (waypoints.Length == 0) return;
            Vector3 target = NextTarget();
            cachedTransform.position = Vector3.MoveTowards(cachedTransform.position, target, speed * Time.deltaTime);
            if (Vector3.Distance(cachedTransform.position, target) <= arriveDistance)
            {
                currentIndex = (currentIndex + 1) % waypoints.Length;
            }
        }
    }
}
