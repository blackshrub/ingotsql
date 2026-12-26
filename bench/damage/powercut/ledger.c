/*
 * Clients that move money between accounts and note every confirmed transaction on a separate disk.
 *
 * Usage: ledger CLIENTS DEVICE. Client c writes the number of its last confirmed transaction to sector c.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <libpq-fe.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static void
run(unsigned c, const char *device)
{
	unsigned   *note;
	int			fd = open(device, O_WRONLY | O_DIRECT);
	PGconn	   *conn = PQconnectdb("host=/tmp user=postgres dbname=postgres");

	if (fd < 0 || PQstatus(conn) != CONNECTION_OK || posix_memalign((void **) &note, 4096, 512))
		exit(1);
	memset(note, 0, 512);
	srandom(time(NULL) * 31 + c);
	for (unsigned n = 1;; n++)
	{
		int			a = 1 + random() % 9000,
					b = a + 1 + random() % 1000,
					amount = 1 + random() % 1000;
		char		sql[400];
		PGresult   *r;

		snprintf(sql, sizeof(sql),
				 "BEGIN; UPDATE account SET balance = balance - %d WHERE id = %d;"
				 "UPDATE account SET balance = balance + %d WHERE id = %d;"
				 "INSERT INTO journal (client, n, a, b, amount) VALUES (%u, %u, %d, %d, %d); COMMIT",
				 amount, a, amount, b, c, n, a, b, amount);
		r = PQexec(conn, sql);
		if (PQresultStatus(r) != PGRES_COMMAND_OK)
		{
			fprintf(stderr, "client %u: %s", c, PQerrorMessage(conn));
			exit(1);
		}
		PQclear(r);
		note[0] = c;
		note[1] = n;
		if (pwrite(fd, note, 512, c * 512) != 512)
			exit(1);
	}
}

int
main(int argc, char **argv)
{
	for (unsigned c = 0; c < (unsigned) atoi(argv[1]); c++)
		if (fork() == 0)
			run(c, argv[2]);
	while (wait(NULL) > 0);
	return 0;
}
